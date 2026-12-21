# Asset Passport

**Offline quality gates for game-ready 3D assets.** Audit an exported glTF/GLB, scan a folder, compare asset revisions, or inspect evaluated Blender meshes — before importing into Unity, Unreal Engine, Godot, or a web renderer.

Asset Passport is an independent, MIT-licensed tool. It provides repeatable metadata checks and budget trends, not a full glTF validator or a guarantee of target-engine frame rate.

## Why use it?

A model can look fine in Blender but carry excessive geometry, unresolved texture paths, missing UVs, or unexpectedly large resources. Asset Passport turns these inspection findings into a portable, machine-readable passport that can be shared in a PR or enforced by a CI job. The CLI never modifies models or fetches remote resources.

- **Asset audit:** glTF 2.0 and binary GLB files; vertex/triangle counts, mesh instances, materials, UV and normal presence, texture header dimensions, package bytes, external-resource checks.
- **Budget profiles:** mobile, desktop and cinematic defaults, with project-specific JSON overrides.
- **Folder scan and regression diff:** compare relative paths and numeric metrics across revisions; catch newly introduced findings.
- **Portable reports:** JSON for tools and an offline HTML report for artists.
- **Blender add-on:** inspect selected meshes or scene meshes after evaluation without applying modifiers, including triangles, UVs, materials, file-backed image references, and transform flags.
- **Read-only MCP:** local inspection tools for assistants that support legacy stdio MCP.

## Getting started

Python 3.10+; no runtime dependencies. From repository root:

```bash
python -m asset_passport audit examples/sample-quad.gltf --profile mobile
python -m asset_passport scan examples --profile mobile --output report.json
python -m asset_passport scan examples --profile mobile --output report.html
```

Optional install into a virtual environment:

```bash
python -m pip install .
asset-passport audit path/to/model.glb --profile desktop
```

Nothing is uploaded. The output is deterministic for the same content and configuration (no timestamps). The sample files are generated original geometry.

### Quality gates in CI

```bash
python -m asset_passport scan ./Assets --profile mobile \
  --budgets examples/strict-budget.json --fail-on warning --output passport.json
```

Exit codes: **0** pass, **1** findings at the selected threshold, **2** command/read/format error. With `--fail-on never`, valid reports do not fail the job; malformed inputs still do.

Custom budget keys:

| Key | Meaning |
| --- | --- |
| max_triangles | Sum of triangle-list/strip/fan triangles over declared mesh primitives |
| max_vertices | Sum of POSITION accessor counts across primitives (may count shared accessors more than once) |
| max_materials | Count of declared material entries |
| max_texture_size | Max known header width/height in pixels |
| max_bytes | Main file plus unique successfully read external resource bytes |

Defaults are illustrative asset-level budgets, not platform requirements. Customize them for the complexity, rendering approach, and hardware of the target project.

### Compare asset revisions

```bash
python -m asset_passport scan ./before --output before.json
python -m asset_passport scan ./after --output after.json
python -m asset_passport diff before.json after.json --output changes.html --fail-on warning
```

The diff reports added/removed/modified assets, metrics deltas and new findings. It matches by report-relative asset name; renamed assets appear removed/added. A changed resource fingerprint can identify a content change without a metric change. `--fail-on warning` fails for newly introduced warnings or errors; added assets are listed, but the scan itself should be used to gate their findings. Use identical profile and overrides for a meaningful revision comparison.

## Blender add-on

Target Blender 4.0+. Real smoke test passed with **Blender 4.3.2**.

1. Download the dedicated add-on ZIP from Releases when supplied, or create it locally:
   ```bash
   cd blender
   python -m zipfile -c asset_passport_addon.zip asset_passport_addon
   ```
2. In Blender, Preferences → Add-ons → Install from Disk, select that ZIP. Enable Asset Passport.
3. In the 3D Viewport, open the N sidebar and choose **Asset Passport**.
4. Select a budget profile; choose selected meshes or entire scene.
5. Click **Inspect assets**. Read the summary or open the generated text block in Blender's Text Editor.
6. Click **Export passport JSON** to write a portable report.

The Blender report uses a scene-inspection schema (`kind: blender_scene`); it is not accepted by the glTF report diff command. Blender object counts include evaluated modifier geometry but do not enumerate all Geometry Nodes or collection instances; they differ from glTF accessor counts. Findings are advisory. The add-on creates a report text block in the current Blender session but does not edit source meshes, apply transforms, or save the .blend file.

## MCP integration

Start the local, dependency-free, read-only stdio server using the repository root as your Python working directory, or install into a venv first:

```bash
python -m asset_passport.mcp --root "/absolute/path/to/project/assets"
```

With the package installed in a venv, Claude Code can launch that Python executable via:

```bash
claude mcp add --transport stdio asset-passport -- /absolute/path/to/venv/bin/python -m asset_passport.mcp --root "/absolute/path/to/project/assets"
```

Use `venv/Scripts/python.exe` on Windows. Two tools: `asset_passport_audit` for one asset and `asset_passport_scan` for a folder; use paths relative to the configured root. Read-only annotations are advertised, and both resolved input paths and external resources are restricted to their allowed directories. No writes or shell-evaluation tools are available.

MCP implements the handshake-based stdio revisions 2024-11-05 through 2025-11-25. It has not been certified with specific clients and does not natively implement the stateless 2026-07-28 revision; a newer client must offer legacy fallback.

## Testing

```bash
python -m unittest discover -s tests -p 'test_*.py' -v
blender -b --factory-startup --python-exit-code 5 --python tests/blender_smoke.py
```

The Python suite covers valid GLTF/GLB, malformed headers, URI safety, budget gating, texture headers, revision fingerprints, output escaping, model-file overwrite protection, node-instance estimates, and real stdio subprocess. The Blender smoke test creates a cube with Subdivision Surface, verifies 48 evaluated triangles and unchanged base mesh, registers the add-on, runs its audit operator, exports and parses JSON, then unregisters.

## Scope and limitations

- Counts are metadata estimates, not decoded geometry validation. Index values, sparse data, geometric degeneracy, texture pixel content, shader cost, draw-call count, engine import settings and actual FPS are not validated.
- Node instance counts include declared nodes, not only the default scene. GPU/collection instancing extensions may require further processing.
- PNG, JPEG and KTX2 header dimensions are probed; unknown formats produce findings. This does not claim image decode or GPU memory calculations.
- Never opens remote URIs. External local resources must resolve within the asset directory; relative references to parent directories are deliberately rejected. CLI limits individual source and JSON sizes and caps cumulative resource bytes; very large datasets may need specialized tools.
- For complete spec conformance use the Khronos glTF Validator. This tool complements it with production budget gates and revision reports.
- Blender UI operator functionality was tested headlessly; visual panel layout and other Blender versions still need testing. Runtime Unity/Unreal import was not tested.

## Contributing

Issues and pull requests welcome, especially for engine-specific profiles, geometry validation, FBX support, Blender UI tests, Unity import hooks, SARIF, and more robust compression/instancing metadata. Do not include unlicensed assets or private game project files.

MIT © 2026 Hasan Can Aksu. Blender, Unity, Unreal Engine and glTF are respective owners' marks; no affiliation is claimed.
