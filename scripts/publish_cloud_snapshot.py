"""Build and publish the database snapshot used by the Streamlit Community Cloud demo.

Restores deploy/data/cxpilot.dump (from scripts/export_demo_db.sh) into a pgserver data directory
(the same Postgres 16 + pgvector build the cloud app runs), packs it as deploy/data/pgdata.tar.gz and
uploads it to a public Hugging Face dataset. Needs `pip install pgserver==0.1.4 huggingface_hub`
and HF_TOKEN (write access).

    python scripts/publish_cloud_snapshot.py [--repo user/cxpilot-demo-db] [--skip-upload]
"""
import argparse
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pgserver

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "deploy" / "data"
SKIP = ("postmaster.pid", "postmaster.opts", ".s.PGSQL")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="ammu0709/cxpilot-demo-db")
    ap.add_argument("--skip-upload", action="store_true")
    args = ap.parse_args()

    dump, pgdata, tarball = DATA / "cxpilot.dump", DATA / "pgdata", DATA / "pgdata.tar.gz"
    if not dump.exists():
        raise SystemExit(f"{dump} is missing: run scripts/export_demo_db.sh first")
    shutil.rmtree(pgdata, ignore_errors=True)

    bin_dir = Path(pgserver.__file__).parent / "pginstall" / "bin"
    srv = pgserver.get_server(str(pgdata), cleanup_mode="stop")
    uri = srv.get_uri("cxpilot")
    srv.psql("CREATE DATABASE cxpilot;")
    # Small /dev/shm on hosted containers (64 MB on Docker, unknown on Streamlit Cloud) breaks parallel
    # index builds, VACUUM and queries; file-backed shared memory avoids that. Applies from the next start.
    srv.psql("ALTER SYSTEM SET dynamic_shared_memory_type = 'mmap';")
    subprocess.run([bin_dir / "pg_restore", "--no-owner", "--no-privileges", "-j", "2", "-d", uri, dump], check=True)
    for sql in ("VACUUM ANALYZE", "CHECKPOINT", "SELECT count(*) FROM reviews"):
        out = subprocess.run([bin_dir / "psql", uri, "-Atc", sql], capture_output=True, text=True,
                             env={**os.environ, "PGOPTIONS": "-c max_parallel_maintenance_workers=0"})
        if out.returncode:
            raise SystemExit(f"{sql} failed: {out.stderr.strip()}")
    print("reviews restored:", out.stdout.strip())
    srv.cleanup()  # clean stop, so the packed directory needs no crash recovery

    with tarfile.open(tarball, "w:gz") as tar:
        tar.add(pgdata, arcname=".", filter=lambda ti: None if Path(ti.name).name.startswith(SKIP)
                or ti.name.endswith(".log") else ti)
    print(f"{tarball} {tarball.stat().st_size / 1e9:.2f} GB")

    if not args.skip_upload:
        from huggingface_hub import HfApi
        api = HfApi(token=os.environ.get("HF_TOKEN"))
        api.create_repo(args.repo, repo_type="dataset", exist_ok=True)
        api.upload_file(path_or_fileobj=tarball, path_in_repo="pgdata.tar.gz", repo_id=args.repo, repo_type="dataset")
        print(f"uploaded: https://huggingface.co/datasets/{args.repo}/resolve/main/pgdata.tar.gz")


if __name__ == "__main__":
    main()
