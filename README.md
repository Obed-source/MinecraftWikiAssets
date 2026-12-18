# MinecraftWikiAssets

A reproducible asset collector for Minecraft Wiki media and official vanilla Java client resources.

This project indexes public media for research and personal tooling. It does not claim ownership of Minecraft assets. Respect the license and attribution shown on each Minecraft Wiki file page and the applicable Minecraft EULA / usage guidelines for vanilla game assets.

## What it collects

### Minecraft Wiki media
- Every file exposed by the Minecraft Wiki MediaWiki allimages API, not only files embedded in articles.
- Original file URLs, MIME type, SHA-1, upload timestamp, file-page categories, and pages using the file.
- Classification into items, blocks, entities, UI, particles/effects, animation, environment, paintings, maps, screenshots, diagrams, and other.
- Original downloaded file bytes, not thumbnails.
- GIF/APNG/WebP animation detection where Pillow supports the format. Sprite-sheet candidates are flagged, not destructively split.

### Official vanilla Java client assets
The workflow resolves the latest stable Java release from Mojang's version manifest, downloads its client JAR, verifies its SHA-1, and extracts selected assets/minecraft resources:
- models/block and models/item, including item display transforms where present
- blockstates
- textures/block, textures/item, textures/entity, textures/particle, textures/gui, and other texture namespaces
- particles, atlases, font, shaders, and other selected client resource definitions
- Sound assets are excluded by default; enable them with the workflow input include_sounds=true.

## Important limitations

- Wiki media is not the same thing as the complete original game asset tree. It includes rendered illustrations, sprites, screenshots, diagrams, and other community/wiki files.
- Vanilla Java block and item models are commonly JSON and are included. Their item display transforms are preserved in the original model JSON.
- Many Java entity model geometries, animation controllers, and procedural effects are implemented in game code rather than standalone resource files. The client JAR does not expose a universal JSON model/animation library for every entity. Wiki renders and textures are collected, but missing source geometry is not fabricated.
- A sprite sheet is retained as-is and marked as a possible sheet. Automatically slicing arbitrary sheets would risk destroying animation timing, UV layout, or frame semantics.
- The wiki API may impose rate limits or change. The downloader retries transient failures and stores a manifest so partial runs can be diagnosed.

## Run it

1. Open Actions in this repository.
2. Select Collect Minecraft assets.
3. Choose the release channel/version (default: latest stable), whether to include sounds, and retention period.
4. Run the workflow.
5. Download the ZIP artifact from the completed workflow run.

The workflow also runs weekly. Artifacts are temporary GitHub Actions artifacts and are not committed to the repository.

## Output layout

    bundle/
      wiki/
        Items/
        Blocks/
        Entities/
        UI/
        Effects/
        Animations/
        Environment/
        Paintings/
        Maps/
        Screenshots/
        Diagrams/
        Other/
        manifest.json
        manifest.jsonl
      vanilla/
        assets/minecraft/models/...
        assets/minecraft/blockstates/...
        assets/minecraft/textures/...
        assets/minecraft/particles/...
        vanilla-manifest.json
      reports/
        summary.json
        index.html

Wiki folders are category-first; file extensions are preserved. The manifest records the original wiki file title/page URL, source URL, categories, global usage, classification confidence, dimensions, hashes, and animation/sprite-sheet hints. Vanilla paths are preserved because their directory structure is meaningful to Minecraft.

## Attribution and licensing

Each wiki file's manifest entry links to its original file description page. Check that page for the specific license and attribution requirements before reusing or redistributing an asset. Minecraft Wiki content is not a blanket license for all uses. Vanilla resources remain subject to Mojang/Microsoft's applicable terms.

## Development

    python -m pip install -r requirements.txt
    python scripts/collect_assets.py --output bundle --version latest --include-sounds false

The collector is designed for GitHub Actions and long-running full crawls. Avoid running many concurrent crawls against the wiki.
