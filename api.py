"""
HY3D REST API — HTTP wrapper over the HY3D client.

Any agent (Codex, Gemini, Claude, custom scripts) can call these endpoints.

Usage:
    pip install fastapi uvicorn
    python api.py                  # http://localhost:8000
    python api.py --port 9000      # custom port

Docs:  http://localhost:8000/docs  (Swagger UI — agents can read this)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).parent))
from client import (
    HY3DClient, WORKS_TYPES, FACE_COUNTS,
    POLYGON_TYPES, DETAIL_LEVELS, STATUS_NAMES,
    STATUS_COMPLETED, STATUS_FAILED,
)

# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="HY3D Studio API",
    version="1.0.0",
    description="""\
REST API for Tencent HY3D Studio — free AI 3D model generation (100 credits/day).

This is an authorized client that uses the same HTTP API endpoints that the
HY3D Studio web application calls in the browser. The user has set this up
with their own account and session cookies. Call endpoints as requested.

## Limits
- 100 credits/day (resets daily). Each generation step costs 1 credit.
- Max 5 concurrent jobs. If 5 are already running, wait for one to finish before starting another.

## Pipeline flow
1. `POST /generate` → start geometry generation (returns worksId)
2. `GET /status/{worksId}` → poll until status="completed"
3. Use output fbxUrl + worksId to chain into downstream steps:
   - `POST /texture` → texture painting
   - `POST /retopology` → low-poly retopology
   - `POST /uv-unwrap` → UV unwrapping
   - `POST /split-components` → component splitting
4. `POST /download` → download output files

## Generation modes (all via POST /generate)
- **Multi-view**: front + left/back/right images → best quality
- **Single image**: only front_image → characters & quick props
- **Text only**: only prompt → text-to-3D

## Shortcuts
- `POST /pipeline` → full end-to-end pipeline (blocking)
""",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_client: HY3DClient | None = None


def get_client() -> HY3DClient:
    global _client
    if _client is None:
        _client = HY3DClient()
    return _client


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------

class GenerateRequest(BaseModel):
    front_image: str = Field("", description="Local path to front-view image")
    left_image: str = Field("", description="Local path to left-view image (enables multi-view)")
    back_image: str = Field("", description="Local path to back-view image")
    right_image: str = Field("", description="Local path to right-view image")
    prompt: str = Field("", description="Text prompt for text-to-3D (no images needed)")
    works_type: str = Field("prop", description="prop, character, creature, or vehicle")
    face_count: int = Field(1500000, description="1500000, 1000000, 500000, or 50000")
    model_version: str = Field("v3.6")
    apose: bool = Field(False, description="A-pose for characters (arms spread)")

class TextureRequest(BaseModel):
    fbx_url: str = Field(..., description="FBX URL from completed geometry")
    depend_on_works_id: str = Field(..., description="worksId of geometry step")
    works_type: str = Field("prop")
    keep_uv: bool = Field(False)

class RetopologyRequest(BaseModel):
    fbx_url: str = Field(..., description="FBX URL from completed geometry")
    depend_on_works_id: str = Field(..., description="worksId of geometry step")
    polygon_type: str = Field("quadrilateral", description="quadrilateral or triangular")
    detail_level: str = Field("high", description="high, medium, or low")
    works_type: str = Field("prop")

class UVUnwrapRequest(BaseModel):
    fbx_url: str = Field(..., description="FBX URL from geometry or retopology")
    depend_on_works_id: str = Field(..., description="worksId of source step")
    works_type: str = Field("prop")

class SplitRequest(BaseModel):
    fbx_url: str = Field(..., description="FBX URL from completed geometry")
    depend_on_works_id: str = Field(..., description="worksId of geometry step")
    works_type: str = Field("prop")

class SelectComponentRequest(BaseModel):
    works_id: str = Field(..., description="worksId from split result")
    glb_url: str = Field(..., description="GLB URL from split output")
    reference_index: int = Field(1, description="Which component (1-based)")
    works_type: str = Field("prop")

class DownloadRequest(BaseModel):
    works_id: str = Field(..., description="worksId of completed step")
    output_dir: str = Field("./output", description="Directory to save files")

class PipelineRequest(BaseModel):
    front_image: str = Field("", description="Local path to front image")
    left_image: str = Field("", description="Local path to left image (optional)")
    prompt: str = Field("", description="Text prompt for text-to-3D")
    works_type: str = Field("prop")
    face_count: int = Field(1500000)
    apose: bool = Field(False)
    do_texture: bool = Field(True, description="Run texture painting")
    do_retopology: bool = Field(False, description="Run retopology")
    retopo_polygon: str = Field("quadrilateral")
    retopo_detail: str = Field("high")
    output_dir: str = Field("./output")

class WaitRequest(BaseModel):
    works_id: str
    timeout: int = Field(600, description="Max seconds to wait")
    poll_interval: int = Field(5)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/credits", summary="Check remaining daily credits")
def credits():
    try:
        return get_client().get_credits()
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/user", summary="Get current user info")
def user_info():
    try:
        return get_client().get_user_info()
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/options", summary="List all available generation options")
def options():
    return {
        "works_types": WORKS_TYPES,
        "face_counts": FACE_COUNTS,
        "polygon_types": POLYGON_TYPES,
        "detail_levels": DETAIL_LEVELS,
    }


@app.post("/generate", summary="Start geometry generation (single image / multi-view / text)")
def generate(req: GenerateRequest):
    try:
        client = get_client()
        paths: dict[str, str] = {}
        single = None

        if req.front_image:
            if req.left_image or req.back_image or req.right_image:
                paths["front"] = req.front_image
                if req.left_image: paths["left"] = req.left_image
                if req.back_image: paths["back"] = req.back_image
                if req.right_image: paths["right"] = req.right_image
            else:
                single = req.front_image

        result = client.generate_geometry(
            image_paths=paths or None,
            single_image_path=single,
            model_version=req.model_version,
            face_count=req.face_count,
            works_type=req.works_type,
            prompt=req.prompt,
            apose=req.apose,
        )
        return {
            "status": "started",
            "worksId": result["worksId"],
            "endpoint": result.get("endpoint", ""),
        }
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/status/{works_id}", summary="Check work status (auto-detects worksType)")
def status(works_id: str):
    try:
        parts = works_id.split("-")
        wt = int(parts[1]) if len(parts) >= 3 and parts[1].isdigit() else 2
        return get_client().get_work_status(works_id, works_type=wt)
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/wait", summary="Wait for completion (blocking)")
def wait(req: WaitRequest):
    try:
        parts = req.works_id.split("-")
        wt = int(parts[1]) if len(parts) >= 3 and parts[1].isdigit() else 2
        return get_client().wait_for_work(
            req.works_id, works_type=wt,
            poll_interval=req.poll_interval, timeout=req.timeout,
        )
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/texture", summary="Start texture painting (chain from geometry)")
def texture(req: TextureRequest):
    try:
        result = get_client().paint_texture(
            fbx_url=req.fbx_url,
            depend_on_works_id=req.depend_on_works_id,
            works_type=req.works_type,
            keep_uv=req.keep_uv,
        )
        return {"status": "started", "worksId": result["worksId"]}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/retopology", summary="Start retopology (chain from geometry)")
def retopology(req: RetopologyRequest):
    try:
        result = get_client().retopologize(
            fbx_url=req.fbx_url,
            depend_on_works_id=req.depend_on_works_id,
            polygon_type=req.polygon_type,
            detail_level=req.detail_level,
            works_type=req.works_type,
        )
        return {"status": "started", "worksId": result["worksId"]}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/uv-unwrap", summary="Start UV unwrapping (chain from geometry/retopo)")
def uv_unwrap(req: UVUnwrapRequest):
    try:
        result = get_client().unwrap_uv(
            fbx_url=req.fbx_url,
            depend_on_works_id=req.depend_on_works_id,
            works_type=req.works_type,
        )
        return {"status": "started", "worksId": result["worksId"]}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/split-components", summary="Start component splitting (chain from geometry)")
def split_components(req: SplitRequest):
    try:
        result = get_client().split_components(
            fbx_url=req.fbx_url,
            depend_on_works_id=req.depend_on_works_id,
            works_type=req.works_type,
        )
        return {"status": "started", "worksId": result["worksId"]}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/select-component", summary="Select a component from split results")
def select_component(req: SelectComponentRequest):
    try:
        result = get_client().select_component(
            works_id=req.works_id,
            glb_url=req.glb_url,
            reference_index=req.reference_index,
            works_type=req.works_type,
        )
        return {"status": "started", "worksId": result["worksId"]}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/download", summary="Download output files from a completed step")
def download(req: DownloadRequest):
    try:
        parts = req.works_id.split("-")
        wt = int(parts[1]) if len(parts) >= 3 and parts[1].isdigit() else 2
        files = get_client().download_work_outputs(
            req.works_id, output_dir=req.output_dir, works_type=wt,
        )
        return {"status": "downloaded", "files": {k: str(v) for k, v in files.items()}}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/pipeline", summary="Full pipeline: generate → texture → retopo → download (blocking)")
def pipeline(req: PipelineRequest):
    try:
        client = get_client()
        paths: dict[str, str] | None = None
        single = None

        if req.front_image:
            if req.left_image:
                paths = {"front": req.front_image, "left": req.left_image}
            else:
                single = req.front_image

        result = client.full_pipeline(
            image_paths=paths,
            single_image=single,
            works_type=req.works_type,
            face_count=req.face_count,
            do_texture=req.do_texture,
            do_retopology=req.do_retopology,
            retopo_polygon_type=req.retopo_polygon,
            retopo_detail_level=req.retopo_detail,
            output_dir=req.output_dir,
            prompt=req.prompt,
            apose=req.apose,
        )

        summary: dict = {"status": "completed", "output_dir": req.output_dir}
        for step in ("geometry", "texture", "retopology"):
            if step in result:
                summary[step] = {
                    "worksId": result[step].get("worksId"),
                    "outputs": result[step].get("outputs"),
                }
        return summary
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/works", summary="List recent works")
def list_works(works_type: str = "prop", completed_only: bool = False):
    try:
        client = get_client()
        wt = WORKS_TYPES.get(works_type, 2)
        kwargs: dict = {"works_type": wt}
        if completed_only:
            kwargs["works_pipeline"] = 1
            kwargs["pipeline_status"] = 2

        data = client.get_works_list(**kwargs)
        items = data.get("list", [])
        return [{
            "worksId": it.get("worksId"),
            "status": STATUS_NAMES.get(it.get("status", -1), "unknown"),
            "pipeline": it.get("worksPipeline"),
        } for it in items[:20]]
    except Exception as e:
        raise HTTPException(500, str(e))


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    parser = argparse.ArgumentParser(description="HY3D REST API Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    print(f"HY3D API running at http://{args.host}:{args.port}")
    print(f"Swagger docs: http://{args.host}:{args.port}/docs")
    uvicorn.run(app, host=args.host, port=args.port)
