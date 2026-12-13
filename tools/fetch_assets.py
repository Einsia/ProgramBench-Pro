#!/usr/bin/env python3
"""Fetch and verify ProgramBench Pro assets from Hugging Face and official OCI registries.

Uses only the Python standard library. Supports:
- Per-task frozen evaluation bundles (`tests-data/<task>.tar.gz`) from Hugging Face
- Prebuilt offline runtime bundles (`runtime-bundles/<task>/<file>`) from Hugging Face
- Direct official OCI image extraction (`ghcr.io`) for `drawdb` and `mealie`

Set HF_ENDPOINT (default: https://huggingface.co) to use a Hugging Face mirror.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / 'assets-manifest.json'
USER_AGENT = 'program-bench-pro-fetch/1.0.0'


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def hf_base_url(manifest: dict) -> str:
    endpoint = os.environ.get('HF_ENDPOINT', 'https://huggingface.co').rstrip('/')
    repo = manifest['hf_repo']
    rev = manifest['hf_revision']
    return f'{endpoint}/datasets/{repo}/resolve/{rev}'


def download_verified(url: str, dest: Path, expected_sha256: str, headers=None, timeout=300, retries=3):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and sha256_file(dest) == expected_sha256:
        print(f'verified: {dest.name}')
        return
    print(f'downloading: {dest.name}', flush=True)
    req_headers = {'User-Agent': USER_AGENT}
    if headers:
        req_headers.update(headers)
    last_exc = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, headers=req_headers)
        with tempfile.TemporaryDirectory(prefix='.pbp-dl-', dir=str(dest.parent)) as tmp:
            pending = Path(tmp) / 'download'
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp, pending.open('wb') as out:
                    shutil.copyfileobj(resp, out, length=1024 * 1024)
            except (OSError, urllib.error.URLError) as exc:
                last_exc = exc
                if attempt < retries:
                    delay = 2 * attempt
                    print(f'retrying {dest.name} ({attempt}/{retries}) after error: {exc}', file=sys.stderr, flush=True)
                    time.sleep(delay)
                    continue
                raise RuntimeError(f'{dest.name}: download failed from {url}: {exc}') from exc
            actual = sha256_file(pending)
            if actual != expected_sha256:
                raise ValueError(f'{dest.name}: sha256 mismatch: expected {expected_sha256}, got {actual}')
            pending.chmod(0o644)
            pending.replace(dest)
        print(f'verified: {dest.name}')
        return
    raise RuntimeError(f'{dest.name}: download failed from {url}: {last_exc}')


def safe_extract_tar(archive: Path, target_dir: Path):
    target_dir = target_dir.resolve()
    with tempfile.TemporaryDirectory(prefix='pbp-extract-', dir=str(target_dir.parent)) as tmp:
        staged = Path(tmp) / 'data'
        staged.mkdir(parents=True, exist_ok=True)
        staged.chmod(0o755)
        staged_resolved = staged.resolve()
        with tarfile.open(archive, 'r:*') as tf:
            for member in tf.getmembers():
                if not member.isfile() and not member.isdir():
                    raise ValueError(f'unexpected non-regular entry in {archive.name}: {member.name}')
                dest = (staged / member.name).resolve()
                if not dest.is_relative_to(staged_resolved):
                    raise ValueError(f'path traversal in {archive.name}: {member.name}')
                if member.isdir():
                    dest.mkdir(parents=True, exist_ok=True)
                    dest.chmod(0o755)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    src = tf.extractfile(member)
                    assert src is not None
                    with dest.open('wb') as out:
                        shutil.copyfileobj(src, out, length=1024 * 1024)
                    dest.chmod(0o644)
        for p in staged.rglob('*'):
            if p.is_dir():
                p.chmod(0o755)
        backup = None
        if target_dir.exists():
            backup = target_dir.parent / (target_dir.name + '.old')
            if backup.exists():
                shutil.rmtree(backup)
            target_dir.rename(backup)
        try:
            staged.rename(target_dir)
        except Exception:
            if backup and backup.exists() and not target_dir.exists():
                backup.rename(target_dir)
            raise
        if backup and backup.exists():
            shutil.rmtree(backup)


def tests_data_present(target_dir: Path, entry: dict) -> bool:
    manifest_file = target_dir / 'manifest.json'
    if not manifest_file.is_file():
        return False
    expected_m = entry.get('manifest_json_sha256')
    if expected_m and sha256_file(manifest_file) != expected_m:
        return False
    count = sum(1 for p in target_dir.rglob('*') if p.is_file())
    return count == entry['files']


def fetch_tests_data(repo_root: Path, manifest: dict, task: str, force: bool = False):
    entry = manifest['tests_data'][task]
    target_dir = repo_root / entry['extract_to']
    if not force and tests_data_present(target_dir, entry):
        print(f'verified: {entry["extract_to"]} ({entry["files"]} files)')
        return
    url = f'{hf_base_url(manifest)}/{entry["hf_path"]}'
    with tempfile.TemporaryDirectory(prefix='pbp-td-') as tmp:
        archive = Path(tmp) / f'{task}.tar.gz'
        download_verified(url, archive, entry['sha256'])
        safe_extract_tar(archive, target_dir)
    if not tests_data_present(target_dir, entry):
        raise RuntimeError(f'{task}: extracted tests/data failed verification')
    print(f'extracted: {entry["extract_to"]} ({entry["files"]} files)')


def fetch_runtime_bundle(repo_root: Path, manifest: dict, task: str, force: bool = False):
    entry = manifest['runtime_bundles'].get(task)
    if not entry:
        return
    dest = repo_root / entry['target_path']
    if force and dest.exists():
        dest.unlink()
    url = f'{hf_base_url(manifest)}/{entry["hf_path"]}'
    download_verified(url, dest, entry['sha256'])


def oci_token(registry: str, repository: str) -> str:
    url = f'https://{registry}/token?service={urllib.parse.quote(registry)}&scope=repository:{urllib.parse.quote(repository)}:pull'
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)['token']


def oci_download_blob(registry: str, repository: str, digest: str, dest: Path):
    assert digest.startswith('sha256:')
    expected = digest.split(':', 1)[1]
    if dest.is_file() and sha256_file(dest) == expected:
        return
    token = oci_token(registry, repository)
    url = f'https://{registry}/v2/{repository}/blobs/{digest}'
    download_verified(url, dest, expected, headers={'Authorization': f'Bearer {token}'}, timeout=600)


def extract_drawdb_oci(repo_root: Path, entry: dict, force: bool = False):
    dest = repo_root / entry['target_path']
    expected = entry['layer_digest'].split(':', 1)[1]
    if not force and dest.is_file() and sha256_file(dest) == expected:
        print(f'verified: {dest.name}')
        return
    oci_download_blob(entry['registry'], entry['repository'], entry['layer_digest'], dest)


def tar_content_digest(archive: Path) -> tuple[int, str]:
    entries = []
    with tarfile.open(archive, 'r:*') as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            name = m.name.lstrip('./')
            mode = 0o755 if (m.mode & 0o111) else 0o644
            h = hashlib.sha256()
            src = tf.extractfile(m)
            assert src is not None
            for chunk in iter(lambda: src.read(1024 * 1024), b''):
                h.update(chunk)
            entries.append((name, mode, h.hexdigest()))
    entries.sort()
    overall = hashlib.sha256()
    for name, mode, digest in entries:
        overall.update(f'{name}\0{mode:o}\0{digest}\n'.encode('utf-8'))
    return len(entries), overall.hexdigest()


def extract_mealie_oci(repo_root: Path, entry: dict, force: bool = False):
    dest = repo_root / entry['target_path']
    expected_archive = entry.get('expected_archive_sha256')
    expected_content = entry.get('expected_content_sha256')
    if not force and dest.is_file():
        if expected_archive and sha256_file(dest) == expected_archive:
            print(f'verified: {dest.name}')
            return
        if expected_content:
            try:
                n_files, c_digest = tar_content_digest(dest)
                if n_files == entry['expected_file_count'] and c_digest == expected_content:
                    print(f'verified: {dest.name}')
                    return
            except (OSError, tarfile.TarError):
                pass
    registry = entry['registry']
    repository = entry['repository']
    manifest_digest = entry['manifest_digest']
    print(f'extracting: {dest.name} from {registry}/{repository}@{manifest_digest[:19]}...', flush=True)
    token = oci_token(registry, repository)
    req = urllib.request.Request(
        f'https://{registry}/v2/{repository}/manifests/{manifest_digest}',
        headers={
            'Authorization': f'Bearer {token}',
            'Accept': 'application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json',
            'User-Agent': USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw_manifest = resp.read()
    actual_m = 'sha256:' + hashlib.sha256(raw_manifest).hexdigest()
    if actual_m != manifest_digest:
        raise ValueError(f'mealie manifest digest mismatch: {actual_m} != {manifest_digest}')
    img_manifest = json.loads(raw_manifest)
    with tempfile.TemporaryDirectory(prefix='pbp-mealie-oci-') as tmp:
        tmp_path = Path(tmp)
        layer_files = []
        for idx, layer in enumerate(img_manifest['layers']):
            lf = tmp_path / f'layer-{idx:02d}.tar'
            oci_download_blob(registry, repository, layer['digest'], lf)
            layer_files.append(lf)

        # Replay OCI layers into an in-memory virtual map of (path -> (kind, payload_or_target, mode))
        # storing only the prefixes needed for mealie's runtime to keep memory bounded.
        wanted_prefixes = (
            'opt/mealie/lib/python3.14/site-packages/',
            'usr/local/lib/python3.14/',
            'usr/local/bin/python3.14',
            'usr/local/lib/libpython3.14.so.1.0',
            'nltk_data/',
            'usr/lib/x86_64-linux-gnu/',
        )
        shared_libs = (
            'libcrypto.so.3',
            'liblber.so.2',
            'libldap.so.2',
            'libsasl2.so.2',
            'libsqlite3.so.0',
            'libssl.so.3',
        )
        extracted_root = tmp_path / 'rootfs'
        extracted_root.mkdir()
        vfs_links = {}

        def keep_path(name: str) -> bool:
            if name in ('usr/local/bin/python3.14', 'usr/local/lib/libpython3.14.so.1.0'):
                return True
            for pref in wanted_prefixes:
                if name.startswith(pref):
                    return True
            return False

        for lf in layer_files:
            with tarfile.open(lf, 'r:*') as tf:
                for m in tf.getmembers():
                    name = m.name.lstrip('./')
                    if not name:
                        continue
                    base = os.path.basename(name)
                    parent = os.path.dirname(name)
                    if base == '.wh..wh..opq':
                        target_dir = extracted_root / parent if parent else extracted_root
                        if target_dir.is_dir():
                            shutil.rmtree(target_dir)
                            target_dir.mkdir(parents=True, exist_ok=True)
                        prefix = parent + '/' if parent else ''
                        for k in list(vfs_links):
                            if k.startswith(prefix):
                                del vfs_links[k]
                        continue
                    if base.startswith('.wh.'):
                        rel_target = (parent + '/' if parent else '') + base[4:]
                        p = extracted_root / rel_target
                        if p.is_symlink() or p.is_file():
                            p.unlink()
                        elif p.is_dir():
                            shutil.rmtree(p)
                        for k in list(vfs_links):
                            if k == rel_target or k.startswith(rel_target + '/'):
                                del vfs_links[k]
                        continue
                    if not keep_path(name):
                        continue
                    out_p = extracted_root / name
                    if m.isdir():
                        out_p.mkdir(parents=True, exist_ok=True)
                    elif m.issym():
                        if out_p.exists() or out_p.is_symlink():
                            out_p.unlink()
                        vfs_links[name] = m.linkname
                    elif m.islnk():
                        lnk = m.linkname.lstrip('./')
                        src_p = extracted_root / lnk
                        if src_p.is_file():
                            out_p.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(src_p, out_p)
                            vfs_links.pop(name, None)
                    elif m.isfile():
                        out_p.parent.mkdir(parents=True, exist_ok=True)
                        if out_p.exists() or out_p.is_symlink():
                            out_p.unlink()
                        src = tf.extractfile(m)
                        assert src is not None
                        with out_p.open('wb') as dst:
                            shutil.copyfileobj(src, dst, length=1024 * 1024)
                        out_p.chmod(0o755 if (m.mode & 0o111) else 0o644)
                        vfs_links.pop(name, None)

        def resolve_in_rootfs(rel_path: str) -> Path:
            cur = rel_path
            for _ in range(20):
                if cur in vfs_links:
                    tgt = vfs_links[cur]
                    cur = tgt.lstrip('/') if tgt.startswith('/') else os.path.normpath(os.path.join(os.path.dirname(cur), tgt))
                else:
                    break
            p = extracted_root / cur
            if not p.is_file():
                raise FileNotFoundError(f'missing expected file in mealie image: {rel_path} -> {cur}')
            return p

        # Assemble exact relocated mealie/ directory matching the reference runtime layout
        staged = tmp_path / 'staged'
        files_to_pack = []  # list of (arcname, src_path, mode)

        def add_file(arcname: str, src_path: Path):
            mode = 0o755 if (src_path.stat().st_mode & 0o111) else 0o644
            files_to_pack.append((arcname, src_path, mode))

        add_file('mealie/python/bin/python3.14', resolve_in_rootfs('usr/local/bin/python3.14'))
        add_file('mealie/python/lib/libpython3.14.so.1.0', resolve_in_rootfs('usr/local/lib/libpython3.14.so.1.0'))
        for lib in shared_libs:
            add_file(f'mealie/lib/{lib}', resolve_in_rootfs(f'usr/lib/x86_64-linux-gnu/{lib}'))

        nltk_root = extracted_root / 'nltk_data'
        for p in sorted(nltk_root.rglob('*')):
            if p.is_file():
                add_file('mealie/nltk_data/' + p.relative_to(nltk_root).as_posix(), p)

        py_root = extracted_root / 'usr/local/lib/python3.14'
        for p in sorted(py_root.rglob('*')):
            if p.is_file():
                rel = p.relative_to(py_root).as_posix()
                if not rel.startswith('site-packages/'):
                    add_file('mealie/python/lib/python3.14/' + rel, p)

        sp_root = extracted_root / 'opt/mealie/lib/python3.14/site-packages'
        for p in sorted(sp_root.rglob('*')):
            if p.is_file():
                add_file('mealie/python/lib/python3.14/site-packages/' + p.relative_to(sp_root).as_posix(), p)

        files_to_pack.sort(key=lambda x: x[0])
        if len(files_to_pack) != entry['expected_file_count']:
            raise RuntimeError(f'mealie file count mismatch: {len(files_to_pack)} != {entry["expected_file_count"]}')

        if expected_content:
            overall = hashlib.sha256()
            for arcname, src_path, mode in files_to_pack:
                overall.update(f'{arcname}\0{mode:o}\0{sha256_file(src_path)}\n'.encode('utf-8'))
            actual_content = overall.hexdigest()
            if actual_content != expected_content:
                raise ValueError(
                    f'{dest.name}: extracted content sha256 mismatch: expected {expected_content}, got {actual_content}'
                )

        # Pack deterministically into mealie-3.29.0-runtime.tar.xz
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.pbp-mealie-', dir=str(dest.parent)) as out_tmp:
            pending = Path(out_tmp) / 'mealie-runtime.tar.xz'
            dirs_added = set()
            with tarfile.open(pending, 'w:xz', format=tarfile.PAX_FORMAT, preset=6) as tf:
                for arcname, src_path, mode in files_to_pack:
                    parts = arcname.split('/')[:-1]
                    for i in range(1, len(parts) + 1):
                        d = '/'.join(parts[:i])
                        if d not in dirs_added:
                            dirs_added.add(d)
                            di = tarfile.TarInfo(d)
                            di.type = tarfile.DIRTYPE
                            di.mode = 0o755
                            di.uid = di.gid = di.mtime = 0
                            di.uname = di.gname = 'root'
                            tf.addfile(di)
                    info = tf.gettarinfo(str(src_path), arcname=arcname)
                    info.mode = mode
                    info.uid = info.gid = info.mtime = 0
                    info.uname = info.gname = 'root'
                    with src_path.open('rb') as stream:
                        tf.addfile(info, stream)

            actual_sha = sha256_file(pending)
            pending.chmod(0o644)
            pending.replace(dest)
        print(f'extracted: {dest.name} ({len(files_to_pack)} files, sha256={actual_sha[:16]})')


def fetch_oci_runtime(repo_root: Path, manifest: dict, task: str, force: bool = False):
    entry = manifest.get('oci_runtimes', {}).get(task)
    if not entry:
        return
    if entry['extractor'] == 'drawdb-layer':
        extract_drawdb_oci(repo_root, entry, force=force)
    elif entry['extractor'] == 'mealie-relocate':
        extract_mealie_oci(repo_root, entry, force=force)
    else:
        raise ValueError(f'unknown OCI extractor: {entry["extractor"]}')


def fetch_task(task: str, *, repo_root: Path = REPO_ROOT, only: str = 'all', force: bool = False):
    manifest = json.loads((repo_root / 'assets-manifest.json').read_text(encoding='utf-8'))
    if task not in manifest['tests_data']:
        raise ValueError(f'unknown task: {task}')
    if only in ('all', 'tests-data'):
        fetch_tests_data(repo_root, manifest, task, force=force)
    if only in ('all', 'runtime'):
        fetch_runtime_bundle(repo_root, manifest, task, force=force)
        fetch_oci_runtime(repo_root, manifest, task, force=force)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--task', action='append', help='task name to fetch (repeatable)')
    group.add_argument('--all', action='store_true', help='fetch assets for all 37 tasks')
    parser.add_argument('--only', choices=('all', 'tests-data', 'runtime'), default='all')
    parser.add_argument('--force', action='store_true', help='re-download/re-extract even if already verified')
    parser.add_argument('--repo-root', type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    manifest = json.loads((args.repo_root / 'assets-manifest.json').read_text(encoding='utf-8'))
    tasks = sorted(manifest['tests_data']) if args.all else args.task
    try:
        for task in tasks:
            fetch_task(task, repo_root=args.repo_root, only=args.only, force=args.force)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'fetch_assets: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
