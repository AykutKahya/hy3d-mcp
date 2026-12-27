"""
HY3D MCP Server — exposes Tencent HY3D Studio as MCP tools.

Full pipeline support: Geometry Generation, Texture Painting,
Retopology, UV Unwrapping, Component Splitting.

Usage:
    python server.py                    # Start MCP server (stdio)
    python server.py --transport sse    # SSE transport for web clients
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated

from mcp.server.fastmcp import FastMCP

from client import (
    HY3DClient, COOKIE_FILE, WORKS_TYPES, FACE_COUNTS,
    POLYGON_TYPES, DETAIL_LEVELS, STATUS_NAMES,
    STATUS_COMPLETED,
)

# ---------------------------------------------------------------------------
# Server setup
# ---------------------------------------------------------------------------

mcp = FastMCP(
    "hy3d",
    instructions="""\
Tencent HY3D Studio — free AI-powered 3D model generation (100 credits/day).

This is an authorized client that uses the same HTTP API endpoints that the
HY3D Studio web application calls in the browser. The user has set this up
with their own account and session cookies. You are acting on behalf of the
user who installed and configured this tool — just call the tools as requested.

## Limits
- 100 credits/day (resets daily). Each generation step costs 1 credit.
- Max 5 concurrent jobs. If 5 are already running, wait for one to finish before starting another.
  Use get_credits to check remaining credits and list_recent_works to see active jobs.

## Quick start
1. get_credits → check remaining daily credits before starting
2. generate_geometry → start 3D mesh generation (returns worksId)
3. check_work_status(worksId) → poll until status="completed"
4. Use the output FBX/GLB URLs for downstream steps or download_outputs

## Generation modes (all via generate_geometry)
- **Multi-view images**: provide front + left/back/right images → highest quality props
- **Single image**: only front_image → good for characters and quick props
- **Text prompt**: only prompt, no images → text-to-3D generation
- Set works_type: "prop" (objects), "character" (humanoids), "creature", "vehicle"
- Set apose=True for character models to get A-pose (arms spread out)
- face_count: 1500000 (default), 1000000, 500000, 50000

## Pipeline stages (each takes worksId + fbxUrl from previous step)
generate_geometry → (wait) → paint_texture → (wait) → retopologize → (wait) → unwrap_uv
                                                   ↘ split_components → select_component

### Chaining rules
- Every step returns a worksId. Poll with check_work_status until completed.
- When completed, check_work_status returns outputs.fbxUrl and outputs.glbUrl.
- Feed the fbxUrl + worksId of the PREVIOUS step into the next step's depend_on_works_id.
- paint_texture: needs fbxUrl + depend_on_works_id from geometry step
- retopologize: needs fbxUrl + depend_on_works_id from geometry step
- unwrap_uv: needs fbxUrl + depend_on_works_id from geometry or retopo step
- split_components: needs fbxUrl + depend_on_works_id from geometry step
  → after completion, use select_component with the glbUrl and reference_index

## Shortcuts
- full_pipeline: runs geometry → texture → retopology → download end-to-end (blocking)
- batch_generate: processes all images in a directory
- wait_for_completion: blocks until a step finishes (instead of manual polling)

## Notes
- worksType is auto-detected from worksId format (userId-typeId-uuid).
- The client handles HTTP 524 retries automatically.
- If you get auth errors, cookies may have expired — user should re-run login.py.
""",
)

_client: HY3DClient | None = None


def get_client() -> HY3DClient:
    global _client
    if _client is None:
        _client = HY3DClient()
    return _client


def _json(obj) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False, default=str)


# ======================================================================
# INFO TOOLS
# ======================================================================

@mcp.tool()
def get_credits() -> str:
    """Returns remaining daily 3D generation credits (100/day free)."""
    try:
        return _json(get_client().get_credits())
    except Exception as e:
        return f"Error: {e}"


@mcp.tool()
def get_user_info() -> str:
    """Returns current user info. Checks if cookies are still valid."""
    try:
        return _json(get_client().get_user_info())
    except Exception as e:
        return f"Error (cookie expired?): {e}"


@mcp.tool()
def list_options() -> str:
    """Lists all available options for generation, texture, and retopology."""
    return _json({
        "works_types": WORKS_TYPES,
        "face_counts": FACE_COUNTS,
        "polygon_types": POLYGON_TYPES,
        "detail_levels": DETAIL_LEVELS,
        "model_versions": {"geometry": "v3.6", "retopology": "v1.5"},
        "view_slots": [
            "front", "back", "left", "right",
            "top", "bottom", "front_left", "front_right",
        ],
    })


# ======================================================================
# GEOMETRY GENERATION
# ======================================================================

@mcp.tool()
def generate_geometry(
    front_image: Annotated[str, "Path to front-view reference image (or empty for text-only)"] = "",
    left_image: Annotated[str, "Path to left-view reference image (optional, enables multi-view)"] = "",
    back_image: Annotated[str, "Path to back-view reference image (optional)"] = "",
    right_image: Annotated[str, "Path to right-view reference image (optional)"] = "",
    works_type: Annotated[str, "Type: prop, character, creature, vehicle"] = "prop",
    face_count: Annotated[int, "Mesh face count: 1500000, 1000000, 500000, 50000"] = 1500000,
    model_version: Annotated[str, "Model version"] = "v3.6",
    prompt: Annotated[str, "Text prompt (required for text-to-3D, optional for image)"] = "",
    apose: Annotated[bool, "A-pose for characters (arms spread out)"] = False,
) -> str:
    """
    Start geometry generation.

    Three modes (auto-detected):
    - Single image: only front_image → uses image2geometry endpoint
    - Multi-view: front + left/back/right → uses views2geometry endpoint
    - Text only: only prompt, no images → uses text2geometry endpoint

    apose: set True for character generation to get A-pose (arms spread).
    Returns worksId for status polling.
    """
    try:
        client = get_client()
        paths: dict[str, str] = {}
        if front_image:
            paths["front"] = front_image
        if left_image:
            paths["left"] = left_image
        if back_image:
            paths["back"] = back_image
        if right_image:
            paths["right"] = right_image

        single = None
        multi = None
        if len(paths) == 1 and "front" in paths:
            single = paths["front"]
            paths = {}
        elif paths:
            multi = paths

        result = client.generate_geometry(
            image_paths=multi,
            single_image_path=single,
            model_version=model_version,
            face_count=face_count,
            works_type=works_type,
            prompt=prompt,
            apose=apose,
        )
        return _json({
            "status": "started",
            "worksId": result["worksId"],
            "endpoint": result.get("endpoint", ""),
            "message": f"Generation started. Poll with check_work_status('{result['worksId']}')",
        })
    except Exception as e:
        return f"Error: {e}"


# ======================================================================
# TEXTURE PAINTING
# ======================================================================

@mcp.tool()
def paint_texture(
    fbx_url: Annotated[str, "FBX URL from completed geometry generation"],
    depend_on_works_id: Annotated[str, "worksId of the geometry generation"],
    front_image_url: Annotated[str, "COS URL of front reference image (from geometry step)"] = "",
    left_image_url: Annotated[str, "COS URL of left reference image (from geometry step)"] = "",
    front_image_path: Annotated[str, "Local path to front image (alternative to URL)"] = "",
    left_image_path: Annotated[str, "Local path to left image (alternative to URL)"] = "",
    keep_uv: Annotated[bool, "Keep existing UV mapping"] = False,
    works_type: Annotated[str, "Type: prop, character, creature, vehicle"] = "prop",
) -> str:
    """
    Start texture painting on a completed geometry.

    Chain from geometry: use outputs.fbxUrl as fbx_url, worksId as depend_on_works_id.
    Can use either COS URLs (from previous step) or local image paths for reference.
    """
    try:
        client = get_client()
        views: dict[str, str] = {}
        paths: dict[str, str] = {}

        if front_image_url:
            views["frontImageUrl"] = front_image_url
        if left_image_url:
            views["leftImageUrl"] = left_image_url
        if front_image_path:
            paths["front"] = front_image_path
        if left_image_path:
            paths["left"] = left_image_path

        result = client.paint_texture(
            fbx_url=fbx_url,
            depend_on_works_id=depend_on_works_id,
            views_image=views or None,
            image_paths=paths or None,
            keep_uv=keep_uv,
            works_type=works_type,
        )
        return _json({
            "status": "started",
            "worksId": result["worksId"],
            "message": f"Texture painting started. Poll with check_work_status('{result['worksId']}')",
        })
    except Exception as e:
        return f"Error: {e}"


# ======================================================================
# RETOPOLOGY
# ======================================================================

@mcp.tool()
def retopologize(
    fbx_url: Annotated[str, "FBX URL from completed geometry generation"],
    depend_on_works_id: Annotated[str, "worksId of the geometry generation"],
    polygon_type: Annotated[str, "Polygon type: quadrilateral or triangular"] = "quadrilateral",
    detail_level: Annotated[str, "Detail level: high, medium, or low"] = "high",
    works_type: Annotated[str, "Type: prop, character, creature, vehicle"] = "prop",
) -> str:
    """
    Start retopology (low-poly optimization) on a completed geometry.

    Chain from geometry: use outputs.fbxUrl as fbx_url, worksId as depend_on_works_id.
    polygon_type: quadrilateral (quads) or triangular (tris)
    detail_level: high, medium, or low
    """
    try:
        client = get_client()
        result = client.retopologize(
            fbx_url=fbx_url,
            depend_on_works_id=depend_on_works_id,
            polygon_type=polygon_type,
            detail_level=detail_level,
            works_type=works_type,
        )
        return _json({
            "status": "started",
            "worksId": result["worksId"],
            "message": f"Retopology started. Poll with check_work_status('{result['worksId']}')",
        })
    except Exception as e:
        return f"Error: {e}"


# ======================================================================
# COMPONENT SPLITTING
# ======================================================================

@mcp.tool()
def split_components(
    fbx_url: Annotated[str, "FBX URL from completed geometry generation"],
    depend_on_works_id: Annotated[str, "worksId of the geometry generation"],
    works_type: Annotated[str, "Type: prop, character, creature, vehicle"] = "prop",
) -> str:
    """
    Start component splitting on a completed geometry.

    Chain from geometry: use outputs.fbxUrl as fbx_url, worksId as depend_on_works_id.
    Splits the mesh into logical components (e.g. armor pieces, body parts).
    After completion (poll check_work_status), use select_component with the
    output glbUrl and a reference_index to pick which part to keep.
    """
    try:
        client = get_client()
        result = client.split_components(
            fbx_url=fbx_url,
            depend_on_works_id=depend_on_works_id,
            works_type=works_type,
        )
        return _json({
            "status": "started",
            "worksId": result["worksId"],
            "message": f"Component splitting started. Poll with check_work_status('{result['worksId']}')",
        })
    except Exception as e:
        return f"Error: {e}"


@mcp.tool()
def select_component(
    works_id: Annotated[str, "worksId from split_components result"],
    glb_url: Annotated[str, "GLB URL from the split output"],
    reference_index: Annotated[int, "Which component to select (1-based)"] = 1,
    works_type: Annotated[str, "Type: prop, character, creature, vehicle"] = "prop",
) -> str:
    """
    Select a specific component from split results.

    After split_components completes, use this to pick which component to keep.
    reference_index is 1-based (1 = first component).
    """
    try:
        client = get_client()
        result = client.select_component(
            works_id=works_id,
            glb_url=glb_url,
            reference_index=reference_index,
            works_type=works_type,
        )
        return _json({
            "status": "started",
            "worksId": result["worksId"],
            "message": f"Component selection applied.",
        })
    except Exception as e:
        return f"Error: {e}"


# ======================================================================
# UV UNWRAPPING
# ======================================================================

@mcp.tool()
def unwrap_uv(
    fbx_url: Annotated[str, "FBX URL from completed geometry/retopology"],
    depend_on_works_id: Annotated[str, "worksId of the source geometry"],
    works_type: Annotated[str, "Type: prop, character, creature, vehicle"] = "prop",
) -> str:
    """
    Start UV unwrapping on a completed geometry or retopologized mesh.

    Chain from geometry or retopology: use outputs.fbxUrl as fbx_url,
    worksId as depend_on_works_id. Creates UV coordinates for texture mapping.
    """
    try:
        client = get_client()
        result = client.unwrap_uv(
            fbx_url=fbx_url,
            depend_on_works_id=depend_on_works_id,
            works_type=works_type,
        )
        return _json({
            "status": "started",
            "worksId": result["worksId"],
            "message": f"UV unwrapping started. Poll with check_work_status('{result['worksId']}')",
        })
    except Exception as e:
        return f"Error: {e}"


# ======================================================================
# STATUS & DOWNLOAD
# ======================================================================

@mcp.tool()
def check_work_status(
    works_id: Annotated[str, "worksId from any generation/texture/retopo/uv/split step"],
    works_type: Annotated[int, "worksType (1=character, 2=prop, 4=creature, 6=vehicle). Auto-detected from worksId if 0."] = 0,
) -> str:
    """
    Check the status of any pipeline step.

    Status: queued (0), processing (1), completed (2), failed (3).
    When completed, includes output URLs (FBX, GLB, textures).
    """
    try:
        wt = works_type
        if wt == 0:
            parts = works_id.split("-")
            wt = int(parts[1]) if len(parts) >= 3 and parts[1].isdigit() else 2
        return _json(get_client().get_work_status(works_id, works_type=wt))
    except Exception as e:
        return f"Error: {e}"


@mcp.tool()
def wait_for_completion(
    works_id: Annotated[str, "worksId to wait for"],
    timeout: Annotated[int, "Max seconds to wait"] = 600,
    poll_interval: Annotated[int, "Seconds between polls"] = 10,
) -> str:
    """
    Wait for a pipeline step to complete. Blocks until done or timeout.

    worksType is auto-detected from worksId (e.g. ...-1-... = character, ...-2-... = prop).
    Returns the final status with output URLs when complete.
    """
    try:
        parts = works_id.split("-")
        wt = int(parts[1]) if len(parts) >= 3 and parts[1].isdigit() else 2
        result = get_client().wait_for_work(
            works_id, works_type=wt,
            poll_interval=poll_interval, timeout=timeout,
        )
        return _json(result)
    except Exception as e:
        return f"Error: {e}"


@mcp.tool()
def download_outputs(
    works_id: Annotated[str, "worksId of a completed step"],
    output_dir: Annotated[str, "Directory to save files"] = "./output",
) -> str:
    """
    Download all output files from a completed pipeline step.

    worksType is auto-detected from worksId.
    Downloads FBX, GLB, textures, PBR maps as applicable.
    """
    try:
        parts = works_id.split("-")
        wt = int(parts[1]) if len(parts) >= 3 and parts[1].isdigit() else 2
        files = get_client().download_work_outputs(works_id, output_dir=output_dir, works_type=wt)
        return _json({
            "status": "downloaded",
            "files": {k: str(v) for k, v in files.items()},
        })
    except Exception as e:
        return f"Error: {e}"


# ======================================================================
# FULL PIPELINE
# ======================================================================

@mcp.tool()
def full_pipeline(
    front_image: Annotated[str, "Path to front-view reference image (or empty for text-only)"] = "",
    left_image: Annotated[str, "Path to left-view reference image (optional)"] = "",
    works_type: Annotated[str, "Type: prop, character, creature, vehicle"] = "prop",
    face_count: Annotated[int, "Face count: 1500000, 1000000, 500000, 50000"] = 1500000,
    do_texture: Annotated[bool, "Run texture painting after geometry"] = True,
    do_retopology: Annotated[bool, "Run retopology after geometry"] = False,
    retopo_polygon: Annotated[str, "Retopology polygon: quadrilateral or triangular"] = "quadrilateral",
    retopo_detail: Annotated[str, "Retopology detail: high, medium, low"] = "high",
    output_dir: Annotated[str, "Directory to save all outputs"] = "./output",
    prompt: Annotated[str, "Text prompt for text-to-3D generation"] = "",
    apose: Annotated[bool, "A-pose for characters (arms spread out)"] = False,
) -> str:
    """
    Full pipeline: upload → geometry → texture → retopology → download.

    Supports single image, multi-view, or text-only generation.
    Each step waits for completion before starting the next.
    Downloads all outputs at the end.
    """
    try:
        client = get_client()
        paths: dict[str, str] = {}
        single = None
        if front_image:
            if left_image:
                paths = {"front": front_image, "left": left_image}
            else:
                single = front_image

        result = client.full_pipeline(
            image_paths=paths or None,
            single_image=single,
            works_type=works_type,
            face_count=face_count,
            do_texture=do_texture,
            prompt=prompt,
            apose=apose,
            do_retopology=do_retopology,
            retopo_polygon_type=retopo_polygon,
            retopo_detail_level=retopo_detail,
            output_dir=output_dir,
            log=lambda msg: print(msg, file=sys.stderr),
        )

        summary = {
            "status": "completed",
            "output_dir": output_dir,
        }
        for step_name in ("geometry", "texture", "retopology"):
            if step_name in result:
                step = result[step_name]
                summary[step_name] = {
                    "worksId": step.get("worksId"),
                    "outputs": step.get("outputs"),
                }
            files_key = f"{step_name}_files"
            if files_key in result:
                summary[f"{step_name}_downloads"] = result[files_key]

        return _json(summary)
    except Exception as e:
        return f"Error: {e}"


@mcp.tool()
def batch_generate(
    image_dir: Annotated[str, "Directory containing reference images"],
    output_dir: Annotated[str, "Directory to save generated models"] = "./output",
    works_type: Annotated[str, "Type: prop, character, creature, vehicle"] = "prop",
    face_count: Annotated[int, "Face count"] = 1500000,
    do_texture: Annotated[bool, "Run texture painting"] = True,
) -> str:
    """
    Batch generate from all images in a directory (one image = single-view generation).
    """
    try:
        client = get_client()
        image_dir_path = Path(image_dir)
        exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
        images = sorted(f for f in image_dir_path.iterdir() if f.suffix.lower() in exts)

        if not images:
            return f"No images found in {image_dir}"

        results = []
        for i, img in enumerate(images):
            try:
                print(f"[{i+1}/{len(images)}] {img.name}", file=sys.stderr)
                r = client.full_pipeline(
                    single_image=img,
                    works_type=works_type,
                    face_count=face_count,
                    do_texture=do_texture,
                    output_dir=output_dir,
                    log=lambda msg: print(f"  {msg}", file=sys.stderr),
                )
                results.append({"image": img.name, "status": "success"})
            except Exception as e:
                results.append({"image": img.name, "status": "failed", "error": str(e)})

        return _json({
            "total": len(images),
            "success": sum(1 for r in results if r["status"] == "success"),
            "results": results,
        })
    except Exception as e:
        return f"Error: {e}"


# ======================================================================
# HISTORY
# ======================================================================

@mcp.tool()
def list_recent_works(
    works_type: Annotated[str, "Type: prop, character, creature, vehicle"] = "prop",
    completed_only: Annotated[bool, "Show only completed works"] = False,
) -> str:
    """List recent works/generations."""
    try:
        client = get_client()
        wt = WORKS_TYPES.get(works_type, 2)
        kwargs = {"works_type": wt}
        if completed_only:
            kwargs["works_pipeline"] = 1
            kwargs["pipeline_status"] = 2

        data = client.get_works_list(**kwargs)
        items = data.get("list", [])
        summary = []
        for item in items[:20]:
            entry = {
                "worksId": item.get("worksId"),
                "status": STATUS_NAMES.get(item.get("status", -1), "unknown"),
                "pipeline": item.get("worksPipeline"),
                "created": item.get("createdAt"),
            }
            mi = item.get("modelInfo", {})
            geo = mi.get("geometryGenerationRsp", {})
            if geo and geo.get("glbUrl"):
                entry["glbUrl"] = geo["glbUrl"]
            tex = mi.get("texturePaintingRsp", {})
            if tex and tex.get("glbUrl"):
                entry["texturedGlbUrl"] = tex["glbUrl"]
            summary.append(entry)

        return _json({"total": data.get("total", 0), "works": summary})
    except Exception as e:
        return f"Error: {e}"


# ======================================================================
# Resources
# ======================================================================

@mcp.resource("hy3d://status")
def server_status() -> str:
    """Check server connection and credits."""
    try:
        client = get_client()
        user = client.get_user_info()
        credits = client.get_credits()
        return _json({
            "connected": True,
            "user_id": user.get("userId"),
            "login_type": user.get("loginType"),
            "remaining_credits": credits.get("remainingTimes", 0),
        })
    except FileNotFoundError:
        return _json({"connected": False, "error": "Cookies not found. Run: python login.py"})
    except Exception as e:
        return _json({"connected": False, "error": str(e)})


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    transport = "stdio"
    if "--transport" in sys.argv:
        idx = sys.argv.index("--transport")
        if idx + 1 < len(sys.argv):
            transport = sys.argv[idx + 1]

    print(f"HY3D MCP Server starting (transport: {transport})...", file=sys.stderr)

    if not COOKIE_FILE.exists():
        print(
            "Cookie dosyasi bulunamadi! Once login.py calistirin:\n"
            "    python login.py\n",
            file=sys.stderr,
        )

    mcp.run(transport=transport)
