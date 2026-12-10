# HY3D MCP Server

MCP server + REST API for [Tencent HY3D Studio](https://hy3d.tencent.ai/studio) — automates the **free** 100 credits/day 3D model generation pipeline.

No paid Tencent Cloud API needed. This drives the web interface directly.

## Features

- **3 generation modes**: multi-view images, single image, text-to-3D
- **Full pipeline**: geometry → texture painting → retopology → UV unwrapping → component splitting
- **MCP server** (15 tools) — for Claude Code, Claude Desktop, Cursor, Windsurf, etc.
- **REST API** (14 endpoints + Swagger docs) — for Codex, Gemini, custom scripts, anything that speaks HTTP
- Automatic worksType detection, 524 retry handling, concurrent job management

## Limits

- **100 credits/day** (resets daily), each step costs 1 credit
- **Max 5 concurrent jobs** — wait for running jobs before starting new ones

## Setup

```bash
git clone https://github.com/AtalanteeNN/hy3d-mcp.git
cd hy3d-mcp
pip install -r requirements.txt
playwright install chromium
```

### First login (saves cookies)

```bash
python login.py
```

Browser opens → log in to hy3d.tencent.ai → cookies are saved to `cookies.json`.

## Usage

### As MCP Server (Claude Code / Claude Desktop)

Add to your `.mcp.json` (global or project):

```json
{
  "mcpServers": {
    "hy3d": {
      "command": "python",
      "args": ["server.py"],
      "cwd": "/path/to/hy3d-mcp"
    }
  }
}
```

### As REST API (Codex / Gemini / any agent)

```bash
python api.py                  # http://localhost:8000
python api.py --port 9000      # custom port
```

Swagger docs at `http://localhost:8000/docs` — agents can read this to discover all endpoints and parameters.

### Quick test

```bash
# Check credits
curl http://localhost:8000/credits

# Generate from text
curl -X POST http://localhost:8000/generate \
  -H "Content-Type: application/json" \
  -d '{"prompt": "a medieval sword", "works_type": "prop", "face_count": 500000}'

# Check status
curl http://localhost:8000/status/<worksId>
```

## MCP Tools (15)

| Tool | Description |
|------|-------------|
| `get_credits` | Check remaining daily credits |
| `get_user_info` | User info & cookie validity check |
| `list_options` | Available face counts, polygon types, etc. |
| `generate_geometry` | Start generation (auto-detects: multi-view / single image / text) |
| `paint_texture` | Texture painting on completed geometry |
| `retopologize` | Low-poly retopology (quad/tri, high/med/low detail) |
| `unwrap_uv` | UV unwrapping |
| `split_components` | Split mesh into logical components |
| `select_component` | Pick a component from split results |
| `check_work_status` | Poll status (auto-detects worksType) |
| `wait_for_completion` | Blocking wait until done |
| `download_outputs` | Download FBX, GLB, textures |
| `full_pipeline` | End-to-end: generate → texture → retopo → download |
| `batch_generate` | Process all images in a directory |
| `list_recent_works` | Recent generation history |

## REST API Endpoints (14)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/credits` | Remaining credits |
| GET | `/user` | User info |
| GET | `/options` | Available options |
| POST | `/generate` | Start generation |
| GET | `/status/{id}` | Check status |
| POST | `/wait` | Wait for completion |
| POST | `/texture` | Texture painting |
| POST | `/retopology` | Retopology |
| POST | `/uv-unwrap` | UV unwrapping |
| POST | `/split-components` | Component splitting |
| POST | `/select-component` | Select component |
| POST | `/download` | Download outputs |
| POST | `/pipeline` | Full pipeline (blocking) |
| GET | `/works` | Recent works list |

## Pipeline Flow

```
generate_geometry ──(wait)──► paint_texture ──(wait)──► download
       │                            │
       ├──(wait)──► retopologize ──(wait)──► download
       │
       ├──(wait)──► unwrap_uv ──(wait)──► download
       │
       └──(wait)──► split_components ──► select_component ──► download
```

**Chaining**: each step returns a `worksId`. Poll with `check_work_status` until `status="completed"`, then pass the output `fbxUrl` + `worksId` to the next step.

## Generation Modes

| Mode | Input | Endpoint | Best for |
|------|-------|----------|----------|
| Multi-view | front + left/back/right images | `views2geometry` | High-quality props |
| Single image | one image | `image2geometry` | Characters, quick props |
| Text | text prompt only | `text2geometry` | Concept exploration |

**works_type**: `prop` (objects), `character` (humanoids), `creature`, `vehicle`

**apose**: set `true` for character models to get A-pose (arms spread out)

**face_count**: `1500000` (default), `1000000`, `500000`, `50000`

## Architecture

```
Any Agent (Claude / Codex / Gemini / scripts)
       │
       ├── MCP (stdio)  ──► server.py
       │                        │
       └── REST (HTTP)  ──► api.py
                                │
                            client.py
                                │
                                ├── curl_cffi (Chrome TLS impersonation)
                                ├── Cookie auth (from login.py)
                                ├── Tencent COS upload (temp credentials)
                                └── /api/game3d/* endpoints
                                        │
                                        ▼
                                hy3d.tencent.ai
```

## Notes

- Cookies expire periodically → re-run `python login.py`
- `image2geometry` (single image, characters) may return HTTP 524 — client retries automatically
- worksType is auto-detected from worksId format, no manual configuration needed
- TencentEdgeOne WAF is bypassed via `curl_cffi` Chrome TLS fingerprint impersonation

## License

MIT
