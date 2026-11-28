---
name: cad
description: Generate architectural drawings, 2D floor plans, and CAD files in AutoCAD DXF and native DWG formats from structured JSON specifications or natural language spatial descriptions. Includes automated layer management, wall polylines, doors, windows, and DWG conversion via LibreDWG or ODA File Converter.
---

# CAD Floor Plan & Architectural Drawing Skill Guide

## Overview

This skill allows Julius to generate precise, AutoCAD-compatible architectural drawings and floor plans from structured room specifications or user prompts, outputting standardized `.dxf` (R2010 format) and native `.dwg` files.

---

## Capabilities & Layer Structure

The CAD generator produces drawings organized into standard CAD layers:

| Layer Name | Color Index | Description |
|---|---|---|
| `WALLS` | 7 (White/Black) | Exterior and interior room bounding polylines with specified wall thickness |
| `DOORS` | 3 (Green) | Swing arcs and door openings |
| `WINDOWS` | 4 (Cyan) | Window glazing and wall cutouts |
| `ROOMS` | 8 (Dark Gray) | Room area outlines and boundaries |
| `TEXT` | 2 (Yellow) | Room labels, title blocks, and annotations |
| `DIMS` | 6 (Magenta) | Dimension lines and measurement markers |

---

## Prerequisites

- Python dependency: `ezdxf` (`pip install ezdxf`)
- Optional native DWG converter: `brew install libredwg` (provides `dxf2dwg`) or ODA File Converter.

---

## Usage Instructions

### 1. Generating a DXF from a Specification

Generate drawings using the bundled python script:

```bash
# Generate sample floor plan (sample_floor_plan.dxf + sample_floor_plan.dwg):
python .agents/skills/cad/scripts/dxf_builder.py

# Generate custom drawing from JSON specification:
python .agents/skills/cad/scripts/dxf_builder.py path/to/spec.json
```

### 2. Specification Format (JSON)

Length units default to meters (`m`):

```json
{
  "title": "Residence Floor Plan",
  "units": "m",
  "wall_thickness": 0.2,
  "rooms": [
    {"name": "Living Room", "x": 0, "y": 0, "w": 6.0, "h": 5.0},
    {"name": "Kitchen",     "x": 6.0, "y": 0, "w": 3.5, "h": 3.0},
    {"name": "Master Bed",  "x": 0, "y": 5.0, "w": 4.5, "h": 4.0},
    {"name": "Bath",        "x": 4.5, "y": 5.0, "w": 2.5, "h": 2.5}
  ],
  "doors": [
    {"x": 3.0, "y": 0, "width": 0.9, "wall": "south"},
    {"x": 6.0, "y": 1.5, "width": 0.8, "wall": "west"}
  ],
  "windows": [
    {"x": 1.5, "y": 9.0, "width": 1.5, "wall": "north"},
    {"x": 0, "y": 2.5, "width": 1.2, "wall": "west"}
  ]
}
```

### 3. Converting DXF to Native DWG

When native `.dwg` is needed, the `dxf_to_dwg.sh` script attempts:
1. Fast local CLI conversion using `dxf2dwg` (LibreDWG, installed via Homebrew)
2. Fallback to `/Applications/ODAFileConverter.app`

```bash
.agents/skills/cad/scripts/dxf_to_dwg.sh drawing.dxf [output.dwg]
```

### 4. Compatibility & Viewing

The resulting files can be opened directly in:
- **AutoCAD / AutoCAD Web**: Full native support
- **LibreCAD**: Open-source 2D CAD viewer
- **Autodesk Fusion 360 / Revit**: Direct DXF/DWG import
