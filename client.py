"""
HY3D API Client — drives hy3d.tencent.ai/studio via its internal HTTP API.

Auth: browser cookies (saved by login.py).
Transport: curl_cffi with Chrome TLS impersonation (TencentEdgeOne WAF bypass).
API namespace: /api/game3d/* for all pipeline operations.
"""

from __future__ import annotations

import json
import os
import string
import random
import time
from pathlib import Path
from typing import Any

from curl_cffi import requests as cffi_requests

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

BASE_URL = "https://hy3d.tencent.ai"
IMPERSONATE = "chrome"

COOKIE_FILE = Path(__file__).parent / "cookies.json"

# worksType mapping (from get_good_case showcase data)
WORKS_TYPES = {
    "character": 1,
    "role": 1,
    "prop": 2,
    "props": 2,
    "creature": 4,
    "vehicle": 6,
}

# Model Face Count presets
FACE_COUNTS = {
    "1.5M": 1500000,
    "1M": 1000000,
    "500k": 500000,
    "50k": 50000,
}

# Retopology polygon types
POLYGON_TYPES = ["quadrilateral", "triangular"]

# Retopology detail levels
DETAIL_LEVELS = ["high", "medium", "low"]

# Status codes from get_works_list
STATUS_QUEUED = 0
STATUS_PROCESSING = 1
STATUS_COMPLETED = 2
STATUS_FAILED = 3

STATUS_NAMES = {0: "queued", 1: "processing", 2: "completed", 3: "failed"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _request_id(length: int = 21) -> str:
    chars = string.ascii_letters + string.digits + "-_"
    return "".join(random.choice(chars) for _ in range(length))


def load_cookies() -> list[dict]:
    if not COOKIE_FILE.exists():
        raise FileNotFoundError(
            f"Cookie dosyasi bulunamadi: {COOKIE_FILE}\n"
            "Once  python login.py  calistirarak giris yapin."
        )
    with open(COOKIE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def cookies_to_header(cookies: list[dict]) -> str:
    return "; ".join(f"{c['name']}={c['value']}" for c in cookies)


# ---------------------------------------------------------------------------
# HY3D Client
# ---------------------------------------------------------------------------

class HY3DClient:
    def __init__(self, cookies: list[dict] | None = None):
        raw = cookies or load_cookies()
        cookie_header = cookies_to_header(raw)
        self._headers = {
            "Cookie": cookie_header,
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/153.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}/studio",
        }

    # -- low-level helpers --------------------------------------------------

    def _get(self, path: str, params: dict | None = None) -> dict:
        url = f"{BASE_URL}{path}"
        r = cffi_requests.get(
            url, headers=self._headers, params=params,
            impersonate=IMPERSONATE, timeout=120,
        )
        r.raise_for_status()
        return r.json()

    def _post(self, path: str, body: dict | None = None, retries: int = 3) -> dict:
        url = f"{BASE_URL}{path}"
        last_err = None
        for attempt in range(retries):
            r = cffi_requests.post(
                url, json=body, headers=self._headers,
                impersonate=IMPERSONATE, timeout=120,
            )
            if r.status_code == 524 and attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()
        return r.json()

    # ======================================================================
    # INFO ENDPOINTS
    # ======================================================================

    def get_user_info(self) -> dict:
        return self._get("/api/3d/getuserinfo")

    def get_credits(self) -> dict:
        result = self._post(
            "/api/game3d/general_info/get_remaining_times",
            body={"requestId": _request_id()},
        )
        return result.get("data", result)

    def get_works_list(
        self,
        works_ids: list[str] | None = None,
        works_type: int = 2,
        works_pipeline: int = 0,
        pipeline_status: int | None = None,
    ) -> dict:
        body: dict[str, Any] = {
            "worksType": works_type,
            "worksPipeline": works_pipeline,
            "worksIds": works_ids or [],
            "requestId": _request_id(),
        }
        if pipeline_status is not None:
            body["pipelineStatus"] = pipeline_status
        result = self._post("/api/game3d/general_info/get_works_list", body=body)
        return result.get("data", result)

    def get_showcase(self) -> dict:
        result = self._post(
            "/api/game3d/general_info/get_good_case",
            body={"requestId": _request_id()},
        )
        return result.get("data", result)

    # ======================================================================
    # UPLOAD
    # ======================================================================

    def upload_image(self, image_path: str | Path) -> str:
        """Upload an image and return its COS resource URL."""
        image_path = Path(image_path)
        if not image_path.exists():
            raise FileNotFoundError(f"Gorsel bulunamadi: {image_path}")

        filename = image_path.name

        # Step 1: Get COS upload credentials
        resp = self._post(
            "/api/game3d/resource/upload",
            body={"fileName": filename, "requestId": _request_id()},
        )
        cos = resp.get("data", resp)

        bucket = cos["bucket"]
        region = cos["region"]
        location = cos["location"].lstrip("/")
        resource_url = cos["resourceUrl"]
        tmp_id = cos["encryptTmpSecretId"]
        tmp_key = cos["encryptTmpSecretKey"]
        token = cos["encryptToken"]

        # Step 2: PUT file to COS
        put_url = f"https://{bucket}.cos.{region}.myqcloud.com/{location}"
        with open(image_path, "rb") as f:
            file_data = f.read()

        r = cffi_requests.put(
            put_url,
            data=file_data,
            headers={
                "x-cos-security-token": token,
                "Content-Type": "application/octet-stream",
                "Authorization": self._cos_auth(tmp_id, tmp_key, "put", f"/{location}"),
            },
            impersonate=IMPERSONATE,
            timeout=120,
        )
        r.raise_for_status()

        return resource_url

    @staticmethod
    def _cos_auth(secret_id: str, secret_key: str, method: str, path: str) -> str:
        """Build a minimal COS v5 Authorization header."""
        import hashlib
        import hmac

        now = int(time.time())
        key_time = f"{now};{now + 1800}"
        sign_key = hmac.new(
            secret_key.encode(), key_time.encode(), hashlib.sha1
        ).hexdigest()
        http_string = f"{method}\n{path}\n\n\n"
        string_to_sign = (
            f"sha1\n{key_time}\n"
            + hashlib.sha1(http_string.encode()).hexdigest()
            + "\n"
        )
        signature = hmac.new(
            sign_key.encode(), string_to_sign.encode(), hashlib.sha1
        ).hexdigest()
        return (
            f"q-sign-algorithm=sha1&q-ak={secret_id}"
            f"&q-sign-time={key_time}&q-key-time={key_time}"
            f"&q-header-list=&q-url-param-list=&q-signature={signature}"
        )

    # ======================================================================
    # GEOMETRY GENERATION
    # ======================================================================

    def generate_geometry(
        self,
        image_urls: dict[str, str] | None = None,
        image_paths: dict[str, str | Path] | None = None,
        single_image_path: str | Path | None = None,
        single_image_url: str | None = None,
        model_version: str = "v3.1",
        face_count: int = 1500000,
        works_type: int | str = "prop",
        prompt: str = "",
        apose: bool = False,
    ) -> dict:
        """
        Start geometry generation (image → 3D mesh).

        Multi-view: pass image_urls/image_paths with keys:
            front, back, left, right, top, bottom, front_left, front_right
            Uses /geometry_generation/views2geometry endpoint.
        Single image: pass single_image_path or single_image_url.
            Uses /geometry_generation/image2geometry endpoint.
        Text only: pass prompt without images.
            Uses /geometry_generation/text2geometry endpoint.
        apose: A-pose for characters (arms spread). Relevant for worksType=1.
        """
        wt = WORKS_TYPES.get(str(works_type), works_type) if isinstance(works_type, str) else works_type

        # Upload local files
        url_map = dict(image_urls or {})
        if image_paths:
            for key, path in image_paths.items():
                url_map[key] = self.upload_image(path)

        single_url = single_image_url
        if single_image_path:
            single_url = self.upload_image(single_image_path)

        # Decide which endpoint to use
        has_multi = any(k in url_map for k in ("front", "back", "left", "right", "top", "bottom"))
        has_single = bool(single_url) or (len(url_map) == 1 and "front" in url_map)

        # TEXT TO GEOMETRY (no images)
        if not url_map and not single_url and prompt:
            body: dict[str, Any] = {
                "prompt": prompt,
                "modelVersion": model_version,
                "apose": apose,
                "faceCount": face_count,
                "worksType": wt,
                "requestId": _request_id(),
            }
            result = self._post("/api/game3d/geometry_generation/text2geometry", body=body)
            return {
                "worksId": result.get("worksId", ""),
                "requestId": result.get("requestId", ""),
                "endpoint": "text2geometry",
                "raw": result,
            }

        # SINGLE IMAGE TO GEOMETRY
        if has_single and not has_multi:
            img_url = single_url or url_map.get("front", "")
            body = {
                "singleImage": img_url,
                "modelVersion": model_version,
                "faceCount": face_count,
                "apose": apose,
                "worksType": wt,
                "requestId": _request_id(),
            }
            if prompt:
                body["prompt"] = prompt
            result = self._post("/api/game3d/geometry_generation/image2geometry", body=body)
            return {
                "worksId": result.get("worksId", ""),
                "requestId": result.get("requestId", ""),
                "endpoint": "image2geometry",
                "raw": result,
            }

        # MULTI-VIEW TO GEOMETRY
        views = {
            "frontImageUrl": "", "backImageUrl": "",
            "leftImageUrl": "", "rightImageUrl": "",
            "topImageUrl": "", "bottomImageUrl": "",
            "frontLeftImageUrl": "", "frontRightImageUrl": "",
        }
        if single_url and "front" not in url_map:
            url_map["front"] = single_url

        view_key_map = {
            "front": "frontImageUrl", "back": "backImageUrl",
            "left": "leftImageUrl", "right": "rightImageUrl",
            "top": "topImageUrl", "bottom": "bottomImageUrl",
            "front_left": "frontLeftImageUrl", "front_right": "frontRightImageUrl",
        }
        for short_key, api_key in view_key_map.items():
            if short_key in url_map:
                views[api_key] = url_map[short_key]

        body = {
            "modelVersion": model_version,
            "viewsImage": views,
            "faceCount": face_count,
            "worksType": wt,
            "requestId": _request_id(),
        }
        if prompt:
            body["prompt"] = prompt

        result = self._post("/api/game3d/geometry_generation/views2geometry", body=body)
        return {
            "worksId": result.get("worksId", ""),
            "requestId": result.get("requestId", ""),
            "endpoint": "views2geometry",
            "raw": result,
        }

    # ======================================================================
    # TEXTURE PAINTING
    # ======================================================================

    def paint_texture(
        self,
        fbx_url: str,
        depend_on_works_id: str,
        views_image: dict[str, str] | None = None,
        image_paths: dict[str, str | Path] | None = None,
        keep_uv: bool = False,
        works_type: int | str = "prop",
    ) -> dict:
        """
        Start texture painting on a generated geometry.

        fbx_url: the FBX URL from completed geometry generation.
        depend_on_works_id: the worksId of the geometry generation.
        views_image: dict with frontImageUrl, leftImageUrl, etc.
        """
        wt = WORKS_TYPES.get(str(works_type), works_type) if isinstance(works_type, str) else works_type

        # Build views from paths if needed
        views = {
            "frontImageUrl": "", "backImageUrl": "",
            "leftImageUrl": "", "rightImageUrl": "",
            "topImageUrl": "", "bottomImageUrl": "",
            "frontLeftImageUrl": "", "frontRightImageUrl": "",
        }
        if views_image:
            views.update(views_image)
        if image_paths:
            view_key_map = {
                "front": "frontImageUrl", "back": "backImageUrl",
                "left": "leftImageUrl", "right": "rightImageUrl",
            }
            for short_key, api_key in view_key_map.items():
                if short_key in image_paths:
                    views[api_key] = self.upload_image(image_paths[short_key])

        body: dict[str, Any] = {
            "fbxUrl": fbx_url,
            "viewsImage": views,
            "dependOnWorksId": depend_on_works_id,
            "keepUv": keep_uv,
            "worksType": wt,
            "requestId": _request_id(),
        }

        result = self._post("/api/game3d/texture_painting/views2texture", body=body)
        return {
            "worksId": result.get("worksId", ""),
            "requestId": result.get("requestId", ""),
            "raw": result,
        }

    # ======================================================================
    # RETOPOLOGY (Low Poly)
    # ======================================================================

    def retopologize(
        self,
        fbx_url: str,
        depend_on_works_id: str,
        polygon_type: str = "quadrilateral",
        detail_level: str = "high",
        model_version: str = "v1.5",
        works_type: int | str = "prop",
    ) -> dict:
        """
        Start retopology on a generated geometry.

        polygon_type: "quadrilateral" or "triangular"
        detail_level: "high", "medium", or "low"
        """
        wt = WORKS_TYPES.get(str(works_type), works_type) if isinstance(works_type, str) else works_type

        body: dict[str, Any] = {
            "fbxUrl": fbx_url,
            "polygonType": polygon_type,
            "detailLevel": detail_level,
            "modelVersion": model_version,
            "dependOnWorksId": depend_on_works_id,
            "worksType": wt,
            "requestId": _request_id(),
        }

        result = self._post("/api/game3d/low_poly_topology/low_poly_topology", body=body)
        return {
            "worksId": result.get("worksId", ""),
            "requestId": result.get("requestId", ""),
            "raw": result,
        }

    # ======================================================================
    # COMPONENT SPLITTING
    # ======================================================================

    def split_components(
        self,
        fbx_url: str,
        depend_on_works_id: str,
        works_type: int | str = "prop",
    ) -> dict:
        """
        Start component splitting analysis (operationType=1).

        Splits a mesh into logical components (e.g. armor pieces).
        """
        wt = WORKS_TYPES.get(str(works_type), works_type) if isinstance(works_type, str) else works_type

        body: dict[str, Any] = {
            "fbxUrl": fbx_url,
            "dependOnWorksId": depend_on_works_id,
            "worksType": wt,
            "operationType": 1,
            "requestId": _request_id(),
        }

        result = self._post("/api/game3d/component_splitting/v1_5/part_split", body=body)
        return {
            "worksId": result.get("worksId", ""),
            "requestId": result.get("requestId", ""),
            "raw": result,
        }

    def select_component(
        self,
        works_id: str,
        glb_url: str,
        reference_index: int = 1,
        user_id: str = "",
        works_type: int | str = "prop",
    ) -> dict:
        """
        Select a component from split results (operationType=2).

        works_id: worksId from split_components result.
        glb_url: GLB URL from the split output.
        reference_index: which component to select (1-based).
        user_id: userId from get_user_info (auto-fetched if empty).
        """
        wt = WORKS_TYPES.get(str(works_type), works_type) if isinstance(works_type, str) else works_type

        if not user_id:
            info = self.get_user_info()
            user_id = info.get("userId", "")

        body: dict[str, Any] = {
            "referenceIndex": reference_index,
            "worksId": works_id,
            "worksType": wt,
            "userId": user_id,
            "operationType": 2,
            "glbUrl": glb_url,
            "requestId": _request_id(),
        }

        result = self._post("/api/game3d/component_splitting/v1_5/part_split", body=body)
        return {
            "worksId": result.get("worksId", ""),
            "requestId": result.get("requestId", ""),
            "raw": result,
        }

    # ======================================================================
    # UV UNWRAPPING
    # ======================================================================

    def unwrap_uv(
        self,
        fbx_url: str,
        depend_on_works_id: str,
        works_type: int | str = "prop",
    ) -> dict:
        """
        Start UV unwrapping on a generated/retopologized geometry.

        fbx_url: FBX URL from geometry or retopology output.
        depend_on_works_id: worksId of the source geometry.
        """
        wt = WORKS_TYPES.get(str(works_type), works_type) if isinstance(works_type, str) else works_type

        body: dict[str, Any] = {
            "fbxUrl": fbx_url,
            "dependOnWorksId": depend_on_works_id,
            "worksType": wt,
            "requestId": _request_id(),
        }

        result = self._post("/api/game3d/uv_unwrapping/uv_unwrapping", body=body)
        return {
            "worksId": result.get("worksId", ""),
            "requestId": result.get("requestId", ""),
            "raw": result,
        }

    # ======================================================================
    # STATUS POLLING
    # ======================================================================

    def get_work_status(self, works_id: str, works_type: int = 2) -> dict:
        """Get the status of a specific work by its ID."""
        data = self.get_works_list(works_ids=[works_id], works_type=works_type)
        items = data.get("list", [])
        if not items:
            return {"status": -1, "statusName": "not_found"}

        item = items[0]
        status = item.get("status", -1)
        result = {
            "status": status,
            "statusName": STATUS_NAMES.get(status, "unknown"),
            "worksId": item.get("worksId", works_id),
            "worksPipeline": item.get("worksPipeline"),
            "aheadTaskNum": item.get("aheadTaskNum", 0),
            "secondsToStart": item.get("secondsToStart", 0),
        }

        model_info = item.get("modelInfo", {})

        # Extract output URLs from completed work
        if status == STATUS_COMPLETED:
            geo = model_info.get("geometryGenerationRsp", {})
            if geo:
                result["outputs"] = {
                    "type": "geometry",
                    "fbxUrl": geo.get("fbxUrl", ""),
                    "glbUrl": geo.get("glbUrl", ""),
                    "imageUrl": geo.get("imageUrl", ""),
                }

            tex = model_info.get("texturePaintingRsp", {})
            if tex and tex.get("fbxUrl"):
                result["outputs"] = {
                    "type": "texture",
                    "fbxUrl": tex.get("fbxUrl", ""),
                    "glbUrl": tex.get("glbUrl", ""),
                    "imageUrl": tex.get("imageUrl", ""),
                    "pbrNormalUrl": tex.get("pbrNormalImageUrl", ""),
                    "pbrMetallicUrl": tex.get("pbrMetallicImageUrl", ""),
                    "quadsInfo": tex.get("quadsInfo", ""),
                }

            reto = model_info.get("lowPolyTopologyRsp", {})
            if reto and reto.get("fbxUrl"):
                result["outputs"] = {
                    "type": "retopology",
                    "fbxUrl": reto.get("fbxUrl", ""),
                    "glbUrl": reto.get("glbUrl", ""),
                }

            uv = model_info.get("uvUnwrappingRsp", {})
            if uv and uv.get("fbxUrl"):
                result["outputs"] = {
                    "type": "uv_unwrapping",
                    "fbxUrl": uv.get("fbxUrl", ""),
                    "glbUrl": uv.get("glbUrl", ""),
                }

            split = model_info.get("componentSplittingRsp", model_info.get("partSplitRsp", {}))
            if split and (split.get("glbUrl") or split.get("fbxUrl")):
                result["outputs"] = {
                    "type": "component_splitting",
                    "fbxUrl": split.get("fbxUrl", ""),
                    "glbUrl": split.get("glbUrl", ""),
                }

        return result

    def wait_for_work(
        self,
        works_id: str,
        works_type: int = 2,
        poll_interval: float = 5.0,
        timeout: float = 600.0,
        callback=None,
    ) -> dict:
        """Poll until a work completes or fails."""
        start = time.time()
        while time.time() - start < timeout:
            status = self.get_work_status(works_id, works_type)

            if callback:
                callback(status)

            if status["status"] == STATUS_COMPLETED:
                return status
            if status["status"] == STATUS_FAILED:
                raise RuntimeError(f"Work failed: {works_id} — {status}")

            time.sleep(poll_interval)

        raise TimeoutError(f"Work {works_id} timed out after {timeout}s")

    # ======================================================================
    # DOWNLOAD
    # ======================================================================

    def download_file(self, url: str, output_path: str | Path) -> Path:
        """Download any file from COS."""
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        r = cffi_requests.get(url, impersonate=IMPERSONATE, timeout=300)
        r.raise_for_status()
        with open(output_path, "wb") as f:
            f.write(r.content)
        return output_path

    def download_work_outputs(
        self,
        works_id: str,
        output_dir: str | Path = ".",
        works_type: int = 2,
        formats: list[str] | None = None,
    ) -> dict[str, Path]:
        """Download all output files from a completed work."""
        status = self.get_work_status(works_id, works_type)
        if status["status"] != STATUS_COMPLETED:
            raise RuntimeError(f"Work not completed (status={status['statusName']})")

        outputs = status.get("outputs", {})
        if not outputs:
            raise ValueError(f"No outputs found for {works_id}")

        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        downloaded = {}

        formats = formats or ["glb", "fbx"]
        prefix = works_id.split("-")[-1][:8]

        for fmt in formats:
            url = outputs.get(f"{fmt}Url", "")
            if url:
                ext = fmt if fmt in ("fbx", "glb") else "bin"
                out_path = output_dir / f"{prefix}_{outputs['type']}.{ext}"
                self.download_file(url, out_path)
                downloaded[fmt] = out_path

        # Download textures if present
        for tex_key in ("imageUrl", "pbrNormalUrl", "pbrMetallicUrl"):
            url = outputs.get(tex_key, "")
            if url:
                ext = Path(url).suffix or ".png"
                name = tex_key.replace("Url", "")
                out_path = output_dir / f"{prefix}_{name}{ext}"
                self.download_file(url, out_path)
                downloaded[name] = out_path

        return downloaded

    # ======================================================================
    # FULL PIPELINE
    # ======================================================================

    def full_pipeline(
        self,
        image_paths: dict[str, str | Path] | None = None,
        single_image: str | Path | None = None,
        works_type: str | int = "prop",
        face_count: int = 1500000,
        model_version: str = "v3.1",
        do_texture: bool = True,
        do_retopology: bool = False,
        retopo_polygon_type: str = "quadrilateral",
        retopo_detail_level: str = "high",
        output_dir: str | Path = "./output",
        poll_interval: float = 5.0,
        timeout: float = 600.0,
        log=None,
        prompt: str = "",
        apose: bool = False,
    ) -> dict:
        """
        Full pipeline: upload → geometry → [texture] → [retopology] → download.

        Returns dict with worksIds and downloaded file paths for each step.
        """
        _log = log or print
        results: dict[str, Any] = {}

        # --- Geometry Generation ---
        _log("Generating geometry...")
        geo = self.generate_geometry(
            image_paths=image_paths,
            single_image_path=single_image,
            model_version=model_version,
            face_count=face_count,
            works_type=works_type,
            prompt=prompt,
            apose=apose,
        )
        geo_id = geo["worksId"]
        _log(f"  Geometry worksId: {geo_id}")

        def _poll_log(status):
            _log(f"  Status: {status['statusName']} (ahead: {status.get('aheadTaskNum', 0)})")

        geo_result = self.wait_for_work(
            geo_id, poll_interval=poll_interval, timeout=timeout, callback=_poll_log,
        )
        _log("  Geometry complete!")
        results["geometry"] = geo_result

        fbx_url = geo_result.get("outputs", {}).get("fbxUrl", "")
        views_image = None
        # Reuse the views from the generation
        if image_paths:
            views_image = {}
            view_key_map = {
                "front": "frontImageUrl", "back": "backImageUrl",
                "left": "leftImageUrl", "right": "rightImageUrl",
            }
            for short_key, api_key in view_key_map.items():
                if short_key in image_paths:
                    views_image[api_key] = self.upload_image(image_paths[short_key])

        # --- Texture Painting ---
        if do_texture and fbx_url:
            _log("Painting texture...")
            tex = self.paint_texture(
                fbx_url=fbx_url,
                depend_on_works_id=geo_id,
                views_image=views_image,
                works_type=works_type,
            )
            tex_id = tex["worksId"]
            _log(f"  Texture worksId: {tex_id}")

            tex_result = self.wait_for_work(
                tex_id, poll_interval=poll_interval, timeout=timeout, callback=_poll_log,
            )
            _log("  Texture complete!")
            results["texture"] = tex_result

        # --- Retopology ---
        if do_retopology and fbx_url:
            _log("Retopologizing...")
            reto = self.retopologize(
                fbx_url=fbx_url,
                depend_on_works_id=geo_id,
                polygon_type=retopo_polygon_type,
                detail_level=retopo_detail_level,
                works_type=works_type,
            )
            reto_id = reto["worksId"]
            _log(f"  Retopology worksId: {reto_id}")

            reto_result = self.wait_for_work(
                reto_id, poll_interval=poll_interval, timeout=timeout, callback=_poll_log,
            )
            _log("  Retopology complete!")
            results["retopology"] = reto_result

        # --- Download all ---
        _log("Downloading outputs...")
        output_dir = Path(output_dir)
        for step_name, step_result in results.items():
            wid = step_result.get("worksId", "")
            if wid and step_result.get("outputs"):
                try:
                    files = self.download_work_outputs(wid, output_dir=output_dir)
                    results[f"{step_name}_files"] = {k: str(v) for k, v in files.items()}
                    _log(f"  {step_name}: {list(files.keys())}")
                except Exception as e:
                    _log(f"  {step_name} download failed: {e}")

        _log("Pipeline complete!")
        return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    client = HY3DClient()

    if len(sys.argv) < 2:
        print("Usage:")
        print("  python client.py credits")
        print("  python client.py user")
        print("  python client.py status <worksId>")
        print("  python client.py generate <image> [face_count]")
        print("  python client.py texture <fbxUrl> <geoWorksId> <frontImg> [leftImg]")
        print("  python client.py retopo <fbxUrl> <geoWorksId> [quad|tri] [high|med|low]")
        print("  python client.py download <worksId> [output_dir]")
        print("  python client.py pipeline <front_img> [left_img] [--no-texture] [--retopo]")
        sys.exit(0)

    cmd = sys.argv[1]

    if cmd == "credits":
        print(json.dumps(client.get_credits(), indent=2))

    elif cmd == "user":
        print(json.dumps(client.get_user_info(), indent=2))

    elif cmd == "status":
        wid = sys.argv[2]
        print(json.dumps(client.get_work_status(wid), indent=2))

    elif cmd == "generate":
        img = sys.argv[2]
        fc = int(sys.argv[3]) if len(sys.argv) > 3 else 1500000
        result = client.generate_geometry(single_image_path=img, face_count=fc)
        print(json.dumps(result, indent=2))

    elif cmd == "texture":
        fbx = sys.argv[2]
        geo_id = sys.argv[3]
        front = sys.argv[4]
        left = sys.argv[5] if len(sys.argv) > 5 else None
        views = {"frontImageUrl": front}
        if left:
            views["leftImageUrl"] = left
        result = client.paint_texture(fbx_url=fbx, depend_on_works_id=geo_id, views_image=views)
        print(json.dumps(result, indent=2))

    elif cmd == "retopo":
        fbx = sys.argv[2]
        geo_id = sys.argv[3]
        poly = sys.argv[4] if len(sys.argv) > 4 else "quadrilateral"
        detail = sys.argv[5] if len(sys.argv) > 5 else "high"
        if poly == "tri":
            poly = "triangular"
        elif poly == "quad":
            poly = "quadrilateral"
        if detail == "med":
            detail = "medium"
        result = client.retopologize(fbx_url=fbx, depend_on_works_id=geo_id,
                                     polygon_type=poly, detail_level=detail)
        print(json.dumps(result, indent=2))

    elif cmd == "download":
        wid = sys.argv[2]
        out = sys.argv[3] if len(sys.argv) > 3 else "./output"
        files = client.download_work_outputs(wid, output_dir=out)
        for name, path in files.items():
            print(f"  {name}: {path}")

    elif cmd == "pipeline":
        paths: dict[str, str] = {"front": sys.argv[2]}
        if len(sys.argv) > 3 and not sys.argv[3].startswith("--"):
            paths["left"] = sys.argv[3]
        args = sys.argv[2:]
        do_tex = "--no-texture" not in args
        do_reto = "--retopo" in args
        result = client.full_pipeline(
            image_paths=paths,
            do_texture=do_tex,
            do_retopology=do_reto,
        )
        print(json.dumps(
            {k: v for k, v in result.items() if not k.endswith("_files")},
            indent=2, default=str,
        ))
