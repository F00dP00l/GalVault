#!/usr/bin/env python3
"""
GalVault Offline Docker Image Context Builder (100% Python 3.10+ stdlib).

Generates a self-contained `FROM scratch` Docker build context (`rootfs.tar` +
`Dockerfile`) by fetching an official `python:3.12-slim` OCI image from Docker
Hub (or a custom registry mirror) on a machine that has internet/proxy access.

Copy the generated output directory to your NAS (e.g.
`/mnt/tank/games/00_Manager/image_build`) so TrueNAS / Docker Compose can build
the image completely offline without reaching Docker Hub.

Usage:
    python build_offline_image.py --out ./image_build
    python build_offline_image.py --out ./image_build --proxy http://127.0.0.1:8080
    python build_offline_image.py --image library/python --tag 3.12-slim --arch amd64 --out ./image_build
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import posixpath
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Set, Tuple

ACCEPT_MANIFESTS = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)


def build_opener(proxy: str = "") -> urllib.request.OpenerDirector:
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    return urllib.request.build_opener()


def http_get_json(
    opener: urllib.request.OpenerDirector,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_registry_token(
    opener: urllib.request.OpenerDirector,
    auth_url: str,
    service: str,
    repo: str,
) -> str:
    params = urllib.parse.urlencode({"service": service, "scope": f"repository:{repo}:pull"})
    data = http_get_json(opener, f"{auth_url}?{params}")
    return str(data.get("token") or data.get("access_token") or "")


def fetch_manifest(
    opener: urllib.request.OpenerDirector,
    registry: str,
    repo: str,
    ref: str,
    token: str,
) -> Dict[str, Any]:
    headers = {"Accept": ACCEPT_MANIFESTS}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"{registry.rstrip('/')}/v2/{repo}/manifests/{ref}"
    return http_get_json(opener, url, headers=headers)


def download_blob(
    opener: urllib.request.OpenerDirector,
    registry: str,
    repo: str,
    digest: str,
    token: str,
    dest_path: str,
) -> None:
    headers: Dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"{registry.rstrip('/')}/v2/{repo}/blobs/{digest}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    with opener.open(req, timeout=120) as resp, open(dest_path, "wb") as out:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)


def _norm_tar_path(name: str) -> str:
    cleaned = posixpath.normpath("/" + name.lstrip("./")).lstrip("/")
    return "" if cleaned == "." else cleaned


def flatten_layers_to_tar(layer_paths: List[str], out_tar_path: str) -> int:
    """
    Merge OCI/Docker gzipped tar layers in order into a single uncompressed
    rootfs.tar, properly applying OCI whiteouts (.wh.<file> and .wh..wh..opq).
    """
    entries: Dict[str, Tuple[tarfile.TarInfo, Optional[bytes]]] = {}
    order: List[str] = []

    def _remove_prefix(prefix: str) -> None:
        to_del = [k for k in entries if k == prefix or k.startswith(prefix + "/")]
        for k in to_del:
            entries.pop(k, None)

    for idx, lpath in enumerate(layer_paths, start=1):
        print(f"  [Layer {idx}/{len(layer_paths)}] Merging {os.path.basename(lpath)} ...", flush=True)
        with tarfile.open(lpath, mode="r:*") as src:
            for member in src.getmembers():
                norm = _norm_tar_path(member.name)
                if not norm:
                    continue
                parent = posixpath.dirname(norm)
                base = posixpath.basename(norm)

                if base == ".wh..wh..opq":
                    # Opaque whiteout: clear prior directory children
                    prefix = parent + "/" if parent else ""
                    to_del = [
                        k for k in entries
                        if (k.startswith(prefix) if prefix else True) and k != parent
                    ]
                    for k in to_del:
                        entries.pop(k, None)
                    continue

                if base.startswith(".wh."):
                    target_name = base[len(".wh."):]
                    target_path = posixpath.join(parent, target_name) if parent else target_name
                    _remove_prefix(target_path)
                    continue

                data: Optional[bytes] = None
                if member.isfile():
                    fobj = src.extractfile(member)
                    data = fobj.read() if fobj is not None else b""

                info = tarfile.TarInfo(name=norm)
                info.type = member.type
                info.mode = member.mode
                info.uid = member.uid
                info.gid = member.gid
                info.uname = member.uname
                info.gname = member.gname
                info.mtime = member.mtime
                info.linkname = member.linkname
                info.devmajor = member.devmajor
                info.devminor = member.devminor
                info.size = len(data) if data is not None else 0

                if norm not in entries:
                    order.append(norm)
                entries[norm] = (info, data)

    written = 0
    tmp_out = out_tar_path + ".tmp"
    with tarfile.open(tmp_out, mode="w") as dst:
        for path in order:
            if path not in entries:
                continue
            info, data = entries[path]
            if data is not None:
                dst.addfile(info, io.BytesIO(data))
            else:
                dst.addfile(info)
            written += 1

    os.replace(tmp_out, out_tar_path)
    return written


def write_dockerfile(
    out_dir: str,
    env_list: List[str],
    workdir: str,
) -> str:
    lines = ["FROM scratch", "ADD rootfs.tar /"]
    for item in env_list:
        if "=" in item:
            k, v = item.split("=", 1)
            escaped = v.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'ENV {k}="{escaped}"')
    lines.append(f"WORKDIR {workdir}")
    lines.append('CMD ["python3", "-u", "server.py"]')
    dockerfile_path = os.path.join(out_dir, "Dockerfile")
    with open(dockerfile_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return dockerfile_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build an offline FROM-scratch Python 3.12 Docker context for GalVault."
    )
    parser.add_argument("--image", default="library/python", help="OCI repository name (default: library/python)")
    parser.add_argument("--tag", default="3.12-slim", help="Image tag (default: 3.12-slim)")
    parser.add_argument("--arch", default="amd64", help="Target CPU architecture (default: amd64)")
    parser.add_argument("--os", dest="target_os", default="linux", help="Target OS (default: linux)")
    parser.add_argument(
        "--registry",
        default="https://registry-1.docker.io",
        help="OCI Registry URL (default: https://registry-1.docker.io)",
    )
    parser.add_argument(
        "--auth-url",
        default="https://auth.docker.io/token",
        help="Bearer token endpoint for Docker Hub (set empty string for anonymous mirror)",
    )
    parser.add_argument(
        "--auth-service",
        default="registry.docker.io",
        help="Bearer token service name (default: registry.docker.io)",
    )
    parser.add_argument("--proxy", default="", help="Optional HTTP/HTTPS proxy URL (e.g. http://127.0.0.1:8080)")
    parser.add_argument("--out", default="./image_build", help="Output directory for rootfs.tar and Dockerfile")
    parser.add_argument(
        "--workdir",
        default="/data/library/00_Manager/server",
        help="Container WORKDIR (default: /data/library/00_Manager/server)",
    )
    args = parser.parse_args()

    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)
    opener = build_opener(args.proxy)

    token = ""
    if args.auth_url:
        print(f"[1/5] Requesting registry token for {args.image}:{args.tag} ...", flush=True)
        token = get_registry_token(opener, args.auth_url, args.auth_service, args.image)

    print(f"[2/5] Fetching manifest for {args.image}:{args.tag} ({args.target_os}/{args.arch}) ...", flush=True)
    manifest = fetch_manifest(opener, args.registry, args.image, args.tag, token)

    if "manifests" in manifest:
        selected_digest = ""
        for entry in manifest["manifests"]:
            plat = entry.get("platform") or {}
            if plat.get("os") == args.target_os and plat.get("architecture") == args.arch:
                selected_digest = entry.get("digest") or ""
                break
        if not selected_digest:
            print(f"ERROR: Could not find {args.target_os}/{args.arch} in manifest list.", file=sys.stderr)
            return 1
        manifest = fetch_manifest(opener, args.registry, args.image, selected_digest, token)

    config_digest = (manifest.get("config") or {}).get("digest")
    layers = manifest.get("layers") or []
    if not config_digest or not layers:
        print("ERROR: Invalid OCI manifest (missing config or layers).", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="galvault_oci_") as tmpdir:
        print("[3/5] Downloading image config and layers ...", flush=True)
        cfg_path = os.path.join(tmpdir, "config.json")
        download_blob(opener, args.registry, args.image, config_digest, token, cfg_path)
        with open(cfg_path, "r", encoding="utf-8") as f:
            img_cfg = json.load(f)
        env_list = (img_cfg.get("config") or {}).get("Env") or [
            "PATH=/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin",
            "LANG=C.UTF-8",
        ]

        layer_files: List[str] = []
        for idx, layer in enumerate(layers, start=1):
            digest = layer["digest"]
            size_mb = round(int(layer.get("size") or 0) / (1024 * 1024), 2)
            print(f"  Downloading layer {idx}/{len(layers)} ({size_mb} MB): {digest[:19]}...", flush=True)
            lpath = os.path.join(tmpdir, f"layer_{idx:02d}.tar.gz")
            download_blob(opener, args.registry, args.image, digest, token, lpath)
            layer_files.append(lpath)

        print("[4/5] Flattening layers into rootfs.tar ...", flush=True)
        rootfs_path = os.path.join(out_dir, "rootfs.tar")
        count = flatten_layers_to_tar(layer_files, rootfs_path)
        size_mb = round(os.path.getsize(rootfs_path) / (1024 * 1024), 2)
        print(f"  Created {rootfs_path} ({count} entries, {size_mb} MB)", flush=True)

    print("[5/5] Writing Dockerfile ...", flush=True)
    df_path = write_dockerfile(out_dir, env_list, args.workdir)
    print(f"Done! Offline Docker build context is ready in:\n  {out_dir}\n  - {df_path}\n  - {rootfs_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
