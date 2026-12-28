# Astro Defenders

Extracted assets from `com.playhardlab.defenders`, version `1.1.98`, made with Unity `6000.3.9f1`.

This is the useful part of a larger extraction: decoded files only, and each file once. It leaves out native code, the encrypted asset bundles, and the dumps of every Unity component and prefab.

## Contents

- `sprites/`, `textures/`: PNG
- `audio/`: WAV
- `models/`: OBJ meshes
- `fonts/`: TTF
- `text/`: text assets, including the Spine atlases
- `localization/`: the readable string tables
- `materials/`, `shaders/`
- `metadata/`: animations, animators, atlases and MonoBehaviours. `spine_dependencies.json` maps each Spine atlas to its skeleton.
- `raw/`: the Android manifest
- `scripts/`: the extraction scripts

## Notes

- The gameplay tables are encrypted in the game and weren't decoded.
- File names start with the Unity asset group they come from.
- `reports/duplicates.tsv` lists the names left out because another file has the same content.
