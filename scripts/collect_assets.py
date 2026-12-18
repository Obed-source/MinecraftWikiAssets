#!/usr/bin/env python3
"""Collect Minecraft Wiki media and selected official vanilla Java client assets."""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import html
import json
import os
import re
import shutil
import sys
import time
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

WIKI_API = "https://minecraft.wiki/api.php"
WIKI_ROOT = "https://minecraft.wiki"
MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
USER_AGENT = "MinecraftWikiAssetsCollector/1.0 (GitHub Actions; asset metadata and research)"
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": USER_AGENT})
retry = Retry(total=5, connect=5, read=5, backoff_factor=1.0,
              status_forcelist=(429, 500, 502, 503, 504),
              allowed_methods=frozenset(["GET"]))
adapter = HTTPAdapter(max_retries=retry, pool_connections=12, pool_maxsize=12)
SESSION.mount("https://", adapter)
SESSION.mount("http://", adapter)

TAXONOMY = [
    ("Animations", [r"\banimat", r"animated"]),
    ("Items/Tools", [r"pickaxe", r"axe", r"shovel", r"hoe", r"fishing.?rod", r"shears", r"flint.?and.?steel", r"brush"]),
    ("Items/Weapons", [r"sword", r"trident", r"bow", r"crossbow", r"arrow", r"mace"]),
    ("Items/Armor", [r"helmet", r"chestplate", r"leggings", r"boots", r"elytra", r"shield", r"armor"]),
    ("Items/Food", [r"apple", r"bread", r"food", r"stew", r"cookie", r"cake", r"fish", r"potion of"]),
    ("Items/Materials", [r"ingot", r"gem", r"diamond", r"emerald", r"raw ", r"nugget", r"coal", r"amethyst", r"quartz", r"redstone dust"]),
    ("Items", [r"item", r"spawn egg", r"bucket", r"compass", r"map", r"book", r"disc", r"banner pattern"]),
    ("Blocks/Redstone", [r"redstone", r"repeater", r"comparator", r"observer", r"piston", r"lever", r"button", r"pressure plate", r"daylight detector"]),
    ("Blocks/Functional", [r"crafting table", r"furnace", r"chest", r"anvil", r"beacon", r"enchant", r"brewing", r"lectern", r"workstation"]),
    ("Blocks/Natural", [r"ore", r"stone", r"dirt", r"sand", r"gravel", r"log", r"leaves", r"grass", r"flower", r"coral", r"ice", r"water", r"lava"]),
    ("Blocks/Building", [r"planks", r"bricks", r"concrete", r"terracotta", r"wool", r"glass", r"stairs", r"slab", r"wall", r"fence", r"door", r"trapdoor"]),
    ("Entities/Bosses", [r"ender dragon", r"wither", r"warden"]),
    ("Entities/Mobs", [r"zombie", r"skeleton", r"creeper", r"spider", r"enderman", r"villager", r"witch", r"pillager", r"mob", r"entity"]),
    ("Entities/Animals", [r"cow", r"pig", r"sheep", r"chicken", r"horse", r"wolf", r"cat", r"fox", r"bee", r"sniffer", r"animal"]),
    ("UI", [r"gui", r"interface", r"inventory", r"hotbar", r"menu", r"button", r"widget", r"hud", r"slot", r"icon"]),
    ("Effects/Particles", [r"particle", r"effect", r"explosion", r"smoke", r"flame", r"spark", r"bubble", r"crit"]),
    ("Environment", [r"biome", r"dimension", r"sky", r"cloud", r"weather", r"sun", r"moon", r"rain", r"snow"]),
    ("Paintings", [r"painting"]),
    ("Maps", [r"map", r"map.?art", r"world.?map"]),
    ("Screenshots", [r"screenshot", r"screen.?shot", r"ingame", r"in.?game"]),
    ("Diagrams", [r"diagram", r"structure", r"redstone.?circuit", r"crafting.?recipe", r"recipe"]),
]
COMPILED = [(name, [re.compile(p, re.I) for p in patterns]) for name, patterns in TAXONOMY]
ANIM_EXT = {".gif", ".apng", ".webp", ".avif", ".mng"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".apng", ".avif", ".svg", ".bmp", ".tif", ".tiff"}

def request_json(url: str, params: dict | None = None) -> dict:
    response = SESSION.get(url, params=params, timeout=(20, 120))
    response.raise_for_status()
    return response.json()

def clean_name(value: str) -> str:
    value = value.replace("File:", "")
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    return value[:220] or "unnamed"

def classify(title: str, categories: list[str], usage: list[str], mime: str) -> tuple[str, str]:
    haystack = " ".join([title, *categories, *usage]).replace("_", " ")
    for category, patterns in COMPILED:
        if any(p.search(haystack) for p in patterns):
            return category, "metadata/name heuristic"
    if mime.startswith("image/"):
        return "Other/Unclassified", "no reliable taxonomy match"
    return "Other/Non-image", "non-image media"

def image_properties(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {"width": None, "height": None, "frames": None,
                              "animated": False, "sprite_sheet_candidate": False}
    try:
        from PIL import Image
        with Image.open(path) as im:
            result["width"], result["height"] = im.size
            result["frames"] = getattr(im, "n_frames", 1)
            result["animated"] = bool(getattr(im, "is_animated", False) or result["frames"] > 1)
            w, h = im.size
            result["sprite_sheet_candidate"] = (
                not result["animated"] and w >= 32 and h >= 32 and
                (w % 16 == 0 or h % 16 == 0) and (w / max(h, 1) >= 2 or h / max(w, 1) >= 2)
            )
    except Exception:
        pass
    return result

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def iter_all_images() -> list[dict]:
    params: dict[str, Any] = {
        "action": "query", "list": "allimages",
        "aiprop": "url|size|sha1|timestamp|mime|mediatype",
        "ailimit": "500", "format": "json", "formatversion": "2"
    }
    results: list[dict] = []
    seen: set[str] = set()
    while True:
        data = request_json(WIKI_API, params)
        for item in data.get("query", {}).get("allimages", []):
            name = item.get("name", "")
            if name and name not in seen:
                seen.add(name)
                results.append(item)
        continuation = data.get("continue")
        if not continuation:
            break
        params.update(continuation)
        print(f"[wiki] enumerated {len(results):,} files", flush=True)
    return results

def enrich_file_metadata(files: list[dict]) -> dict[str, dict]:
    enriched: dict[str, dict] = {}
    titles = [f"File:{f['name']}" for f in files if f.get("name")]
    for offset in range(0, len(titles), 40):
        batch = titles[offset:offset + 40]
        data = request_json(WIKI_API, {
            "action": "query", "prop": "categories|globalusage|imageinfo",
            "titles": "|".join(batch), "cllimit": "max", "gulimit": "max",
            "iiprop": "url|size|mime|sha1|timestamp", "format": "json",
            "formatversion": "2"
        })
        for page in data.get("query", {}).get("pages", []):
            cats = [c.get("title", "").replace("Category:", "") for c in page.get("categories", [])]
            usages = [u.get("title", "").replace("_", " ") for u in page.get("globalusage", [])]
            info = (page.get("imageinfo") or [{}])[0]
            enriched[page.get("title", "").replace("File:", "")] = {
                "pageid": page.get("pageid"),
                "file_page": page.get("fullurl") or
                    f"{WIKI_ROOT}/wiki/{quote(page.get('title', '').replace(' ', '_'))}",
                "categories": cats, "global_usage": usages, "imageinfo": info
            }
        if offset and offset % 400 == 0:
            print(f"[wiki] enriched metadata {min(offset + 40, len(titles)):,}/{len(titles):,}", flush=True)
        time.sleep(0.08)
    return enriched

def download_one(item: dict, meta: dict, root: Path) -> dict:
    name = item.get("name", "unknown")
    mime = (item.get("mime") or meta.get("imageinfo", {}).get("mime") or "").lower()
    category, reason = classify(name, meta.get("categories", []), meta.get("global_usage", []), mime)
    ext = Path(name).suffix.lower()
    folder = root / category
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / clean_name(name)
    url = item.get("url") or meta.get("imageinfo", {}).get("url")
    record: dict[str, Any] = {
        "source": "minecraft-wiki", "title": name, "file_page": meta.get("file_page"),
        "source_url": url, "mime": mime, "extension": ext,
        "wiki_categories": meta.get("categories", []), "global_usage": meta.get("global_usage", []),
        "classification": category, "classification_reason": reason,
        "wiki_sha1": item.get("sha1"), "upload_timestamp": item.get("timestamp"),
        "wiki_size_bytes": item.get("size"), "local_path": None, "download_status": "pending"
    }
    if not url:
        record["download_status"] = "missing-url"
        return record
    if target.exists() and target.stat().st_size:
        record["download_status"] = "already-present"
    else:
        try:
            with SESSION.get(url, stream=True, timeout=(30, 180)) as response:
                response.raise_for_status()
                temp = target.with_suffix(target.suffix + ".part")
                with temp.open("wb") as out:
                    for chunk in response.iter_content(1024 * 256):
                        if chunk:
                            out.write(chunk)
                if temp.stat().st_size == 0:
                    temp.unlink(missing_ok=True)
                    raise ValueError("empty download")
                temp.replace(target)
            record["download_status"] = "downloaded"
        except Exception as exc:
            record["download_status"] = "failed"
            record["error"] = str(exc)[:500]
            return record
    record["local_path"] = str(target)
    record["size_bytes"] = target.stat().st_size
    record["sha256"] = sha256_file(target)
    if ext in IMAGE_EXT or mime.startswith("image/"):
        record.update(image_properties(target))
    else:
        record.update({"width": None, "height": None, "frames": None,
                       "animated": ext in ANIM_EXT, "sprite_sheet_candidate": False})
    if record.get("animated") and category != "Animations":
        record["original_classification"] = category
        record["classification"] = "Animations"
        animation_folder = root / "Animations"
        animation_folder.mkdir(parents=True, exist_ok=True)
        animation_target = animation_folder / target.name
        if target != animation_target:
            if animation_target.exists():
                animation_target = animation_folder / (target.stem + "_" + record["sha256"][:8] + target.suffix)
            target.replace(animation_target)
            record["local_path"] = str(animation_target)
    return record

def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def collect_wiki(output: Path, workers: int) -> list[dict]:
    wiki_root = output / "wiki"
    wiki_root.mkdir(parents=True, exist_ok=True)
    files = iter_all_images()
    print(f"[wiki] found {len(files):,} file records", flush=True)
    metadata = enrich_file_metadata(files)
    records: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(download_one, item, metadata.get(item.get("name", ""), {}), wiki_root)
                   for item in files]
        for index, future in enumerate(concurrent.futures.as_completed(futures), 1):
            try:
                records.append(future.result())
            except Exception as exc:
                records.append({"source": "minecraft-wiki", "download_status": "failed",
                                "error": str(exc)[:500]})
            if index % 100 == 0 or index == len(futures):
                print(f"[wiki] processed {index:,}/{len(futures):,}", flush=True)
    records.sort(key=lambda r: (r.get("classification", ""), r.get("title", "")))
    write_json(wiki_root / "manifest.json", records)
    with (wiki_root / "manifest.jsonl").open("w", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return records

def resolve_version(version: str) -> tuple[str, dict]:
    manifest = request_json(MANIFEST_URL)
    version_id = manifest["latest"]["release"] if version == "latest" else version
    entry = next((v for v in manifest["versions"] if v["id"] == version_id), None)
    if not entry:
        raise ValueError(f"Unknown Minecraft Java version: {version_id}")
    return version_id, request_json(entry["url"])

def collect_vanilla(output: Path, version: str, include_sounds: bool) -> list[dict]:
    version_id, version_data = resolve_version(version)
    client = version_data.get("downloads", {}).get("client")
    if not client:
        raise RuntimeError(f"No client JAR published for {version_id}")
    work = output / "_work"
    work.mkdir(parents=True, exist_ok=True)
    jar_path = work / f"minecraft-{version_id}-client.jar"
    print(f"[vanilla] downloading Java client {version_id}", flush=True)
    with SESSION.get(client["url"], stream=True, timeout=(30, 300)) as response:
        response.raise_for_status()
        with jar_path.open("wb") as out:
            for chunk in response.iter_content(1024 * 1024):
                if chunk:
                    out.write(chunk)
    digest = hashlib.sha1()
    with jar_path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest()
    expected = client.get("sha1")
    if expected and actual.lower() != expected.lower():
        raise RuntimeError(f"Client JAR SHA-1 mismatch: expected {expected}, got {actual}")
    vanilla_root = output / "vanilla" / "assets" / "minecraft"
    vanilla_root.mkdir(parents=True, exist_ok=True)
    prefixes = (
        "assets/minecraft/models/", "assets/minecraft/blockstates/",
        "assets/minecraft/textures/", "assets/minecraft/particles/",
        "assets/minecraft/atlases/", "assets/minecraft/font/",
        "assets/minecraft/shaders/", "assets/minecraft/equipment/",
        "assets/minecraft/items/", "assets/minecraft/waypoint/",
    )
    if include_sounds:
        prefixes += ("assets/minecraft/sounds/", "assets/minecraft/sounds.json")
    records = []
    with zipfile.ZipFile(jar_path) as archive:
        for info in archive.infolist():
            name = info.filename
            if not name.startswith(prefixes) or info.is_dir():
                continue
            relative = name[len("assets/minecraft/"):]
            destination = vanilla_root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, destination.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            records.append({
                "path": f"assets/minecraft/{relative}", "size_bytes": info.file_size,
                "sha1": hashlib.sha1(destination.read_bytes()).hexdigest()
            })
    write_json(output / "vanilla" / "vanilla-manifest.json", {
        "game": "Minecraft Java Edition", "version": version_id,
        "version_type": version_data.get("type"), "client_jar_sha1": actual,
        "client_jar_url": client["url"], "includes_sounds": include_sounds,
        "files": records,
        "notes": [
            "Original client asset paths are preserved.",
            "Block/item model JSON retains display transforms and parent relationships.",
            "Entity geometry and many animation systems are code-defined and are not universally present as standalone files."
        ]
    })
    jar_path.unlink(missing_ok=True)
    try:
        work.rmdir()
    except OSError:
        pass
    print(f"[vanilla] extracted {len(records):,} files from {version_id}", flush=True)
    return records

def build_report(output: Path, wiki: list[dict], vanilla: list[dict], version: str) -> None:
    counts: dict[str, int] = {}
    for item in wiki:
        key = item.get("classification", "Other/Unclassified")
        counts[key] = counts.get(key, 0) + 1
    successful = sum(1 for x in wiki if x.get("download_status") in ("downloaded", "already-present"))
    animated = sum(1 for x in wiki if x.get("animated"))
    report = {
        "wiki_total": len(wiki), "wiki_downloaded_or_present": successful,
        "wiki_failed": sum(1 for x in wiki if x.get("download_status") == "failed"),
        "wiki_animated": animated, "wiki_categories": dict(sorted(counts.items())),
        "vanilla_version": version, "vanilla_files": len(vanilla),
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    }
    reports = output / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    write_json(reports / "summary.json", report)
    rows = "".join(f"<tr><td>{html.escape(k)}</td><td>{v:,}</td></tr>" for k, v in sorted(counts.items()))
    page = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Minecraft asset collection</title><style>
body{{font:16px system-ui;max-width:1000px;margin:40px auto;padding:0 20px;background:#111;color:#eee}}
h1{{font-size:2rem}}.stats{{display:flex;gap:12px;flex-wrap:wrap}}.stat{{background:#222;padding:16px 20px;border-radius:10px}}
table{{border-collapse:collapse;width:100%;margin-top:24px}}td,th{{padding:10px;border-bottom:1px solid #444;text-align:left}}
small{{color:#aaa}}a{{color:#8ecbff}}</style><h1>Minecraft asset collection</h1>
<p>Wiki media plus official vanilla Java client resources.</p><div class="stats">
<div class="stat"><b>{len(wiki):,}</b><br><small>Wiki files indexed</small></div>
<div class="stat"><b>{successful:,}</b><br><small>Wiki files downloaded</small></div>
<div class="stat"><b>{animated:,}</b><br><small>Animated files detected</small></div>
<div class="stat"><b>{len(vanilla):,}</b><br><small>Vanilla files extracted</small></div></div>
<h2>Wiki classification</h2><table><tr><th>Category</th><th>Files</th></tr>{rows}</table>
<p><a href="../wiki/manifest.json">Wiki manifest JSON</a> · <a href="../vanilla/vanilla-manifest.json">Vanilla manifest JSON</a></p>
<p><small>Generated {html.escape(report["generated_at_utc"])}. Consult each original file page for licensing and attribution.</small></p></html>"""
    (reports / "index.html").write_text(page, encoding="utf-8")

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="bundle")
    parser.add_argument("--version", default="latest")
    parser.add_argument("--include-sounds", choices=("true", "false"), default="false")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--skip-wiki", action="store_true")
    parser.add_argument("--skip-vanilla", action="store_true")
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    wiki = [] if args.skip_wiki else collect_wiki(output, max(1, min(args.workers, 8)))
    vanilla = [] if args.skip_vanilla else collect_vanilla(
        output, args.version, args.include_sounds == "true"
    )
    build_report(output, wiki, vanilla, args.version)
    print(f"[done] bundle ready at {output.resolve()}", flush=True)
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("Interrupted", file=sys.stderr)
        raise SystemExit(130)
