"""CLI entry point for MediaHub."""

from __future__ import annotations

import argparse
import pathlib
import signal
import sqlite3
import sys

from mediahub.scan import scan
from mediahub.settings import load
from mediahub.prepare import run_prepare
from mediahub.embed import run_embed, GemmaEmbedder
from mediahub.describe import run_describe, OllamaUnavailable
from mediahub.cluster import run_cluster
from mediahub.db import connection, init_db
from mediahub.faces import FaceFinder, install as install_faces, installed as faces_installed, run_faces
from mediahub.folders import scanned


def main(argv: list[str] | None = None) -> int:
    """Parse args and run the requested command. Returns 0 on success."""
    parser = argparse.ArgumentParser(
        prog="mediahub",
        description="Find and ingest media into a SQLite database.",
    )
    subparsers = parser.add_subparsers(dest="command")

    # ingest
    ingest_parser = subparsers.add_parser("ingest", help="Run all four stages")
    ingest_parser.add_argument("dir", help="Directory to scan")
    ingest_parser.add_argument("--limit", type=int, default=None,
                               help="Cap assets prepared/embedded/described")

    # status
    subparsers.add_parser("status", help="Counts per stage and errors")

    # retry
    subparsers.add_parser("retry", help="Clear error rows for re-ingest")

    # show
    show_parser = subparsers.add_parser("show", help="Everything about one file")
    show_parser.add_argument("path", help="File path to show")

    # search
    search_parser = subparsers.add_parser("search", help="Keyword matches")
    search_parser.add_argument("words", help="Words to search for")

    # similar
    similar_parser = subparsers.add_parser("similar", help="Find similar by embedding")
    similar_parser.add_argument("words", help="Words to match")

    # cluster
    cluster_parser = subparsers.add_parser("cluster", help="Cluster similar media")
    cluster_parser.add_argument("--count", type=int, default=None,
                                help="Override number of groups")

    # faces
    faces_parser = subparsers.add_parser("faces", help="Find faces and match them to the names you gave")
    faces_parser.add_argument("--install", action="store_true", help="Download the face models (39 MB) if they are missing")

    # serve
    serve_parser = subparsers.add_parser("serve", help="Start local HTTP server")
    serve_parser.add_argument("--port", type=int, default=8765,
                              help="Port to listen on (default: 8765)")

    args = parser.parse_args(argv)

    if args.command == "ingest":
        root = pathlib.Path(args.dir)
        project_dir = pathlib.Path.cwd()

        # Load settings from mediahub.toml
        try:
            settings = load(project_dir)
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        # Use data_dir from settings
        data_dir = project_dir / settings.data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        db_path = data_dir / "mediahub.db"
        limit = args.limit

        result = scan(root, db_path)
        print(f"Scanned: {result.photos} photos, {result.videos} videos, "
              f"{result.duplicates} duplicates, {result.total_size} bytes total")
        if result.errors:
            print("Scan errors:")
            for path, err in result.errors:
                print(f"  {path}: {err}")
        if result.scan_failed and not result.photos + result.videos:
            print(f"Error: nothing could be read in {root}: {result.errors[0][1] if result.errors else 'unknown reason'}")
            return 1
        if result.scan_failed:
            print("Warning: some folders or files could not be read. The others are used.")
        with connection(db_path) as conn:
            scanned(conn, root.resolve())

        if result is not None:
            print(f"\nPreparing up to {limit} assets...")
            try:
                with connection(db_path) as conn:
                    done, failed = run_prepare(
                        conn, data_dir, settings, limit,
                    )
                    print(f"Prepare {done}/{limit}" if limit else f"Prepare {done}")
                print(f"Prepared: {done}, errors: {failed}")
            except KeyboardInterrupt:
                print("\nPrepare interrupted.", file=sys.stderr)
                return 1

            # Run embed after prepare
            print(f"\nEmbedding up to {limit} assets...")
            try:
                def _make_embedder(name):
                    from mediahub.embed import GemmaEmbedder
                    return GemmaEmbedder(name)

                with connection(db_path) as conn:
                    done, failed = run_embed(
                        conn, data_dir, settings, limit, _make_embedder,
                    )
                    print(f"Embed {done}/{limit}" if limit else f"Embed {done}")
                print(f"Embedded: {done}, errors: {failed}")
            except RuntimeError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1
            except KeyboardInterrupt:
                print("\nEmbed interrupted.", file=sys.stderr)
                return 1

            # Find faces before the slow descriptions
            if faces_installed(data_dir):
                print("\nFinding faces...")
                try:
                    with connection(db_path) as conn:
                        done, failed = run_faces(conn, data_dir, limit, FaceFinder)
                    print(f"Faces: {done} items, errors: {failed}")
                except KeyboardInterrupt:
                    print("\nFaces interrupted.", file=sys.stderr)
                    return 1

            # Run describe after embed
            print(f"\nDescribing up to {limit} assets...")
            try:
                def _make_ask(url, model, prompt, image_paths, **kwargs):
                    from mediahub.describe import ask_ollama
                    return ask_ollama(url, model, prompt, image_paths, **kwargs)

                with connection(db_path) as conn:
                    done, failed = run_describe(
                        conn, data_dir, settings, limit, _make_ask,
                    )
                    print(f"Describe {done}/{limit}" if limit else f"Describe {done}")
                print(f"Described: {done}, errors: {failed}")
            except RuntimeError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1
            except KeyboardInterrupt:
                print("\nDescribe interrupted.", file=sys.stderr)
                return 1

            # Run clustering
            print("\nClustering...")
            try:
                with connection(db_path) as conn:
                    n = run_cluster(conn, settings.embed_model)
                print(f"Clusters: {n} groups")
            except KeyboardInterrupt:
                print("\nClustering interrupted.", file=sys.stderr)
                return 1

        return 0

    elif args.command == "status":
        root = pathlib.Path.cwd()
        try:
            settings = load(root)
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        data_dir = root / settings.data_dir
        db_path = data_dir / "mediahub.db"

        with connection(db_path) as conn:
            total_files = conn.execute(
                "SELECT COUNT(*) FROM files"
            ).fetchone()[0]
            missing_files = conn.execute(
                "SELECT COUNT(*) FROM files WHERE missing_since IS NOT NULL"
            ).fetchone()[0]
            total_assets = conn.execute(
                "SELECT COUNT(*) FROM assets"
            ).fetchone()[0]

            print(f"Files: {total_files} total, {missing_files} missing")
            print(f"Assets: {total_assets}")

            for stage in ("prepare", "embed", "describe"):
                done = conn.execute(
                    "SELECT COUNT(*) FROM stage_status WHERE stage=? AND status='done'",
                    (stage,),
                ).fetchone()[0]
                failed = conn.execute(
                    "SELECT COUNT(*) FROM stage_status WHERE stage=? AND status='error'",
                    (stage,),
                ).fetchone()[0]
                waiting = conn.execute(
                    "SELECT COUNT(*) FROM assets WHERE id NOT IN "
                    "(SELECT asset_id FROM stage_status WHERE stage=?) "
                    "AND id IN (SELECT f.asset_id FROM files f WHERE f.missing_since IS NULL)",
                    (stage,),
                ).fetchone()[0]
                print(f"  {stage}: done={done}, failed={failed}, waiting={waiting}")

            errors = conn.execute(
                "SELECT ss.asset_id, ss.error, f.path "
                "FROM stage_status ss "
                "JOIN files f ON f.asset_id = ss.asset_id "
                "WHERE ss.status = 'error' "
                "ORDER BY ss.asset_id"
            ).fetchall()
            if errors:
                print("Errors:")
                for asset_id, error, path in errors:
                    print(f"  asset {asset_id} ({path}): {error}")

        return 0

    elif args.command == "retry":
        root = pathlib.Path.cwd()
        try:
            settings = load(root)
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        data_dir = root / settings.data_dir
        db_path = data_dir / "mediahub.db"

        with connection(db_path) as conn:
            rows = conn.execute(
                "SELECT asset_id FROM stage_status WHERE status = 'error'"
            ).fetchall()
            count = len(rows)
            for asset_id, in rows:
                conn.execute(
                    "DELETE FROM stage_status WHERE asset_id = ? AND status = 'error'",
                    (asset_id,),
                )
        print(f"Deleted {count} error rows.")
        return 0

    elif args.command == "show":
        root = pathlib.Path.cwd()
        try:
            settings = load(root)
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        data_dir = root / settings.data_dir
        db_path = data_dir / "mediahub.db"

        file_path = pathlib.Path(args.path).resolve()

        with connection(db_path) as conn:
            # Find the asset for this file path
            cur = conn.execute(
                "SELECT a.id FROM assets a JOIN files f ON f.asset_id = a.id "
                "WHERE f.path = ?",
                (str(file_path),),
            )
            row = cur.fetchone()
            if row is None:
                print(f"No asset found for {file_path}")
                return 1
            asset_id = row[0]

            # Asset details
            asset = conn.execute(
                "SELECT id, fingerprint, kind, size_bytes, mime_type, "
                "width, height, duration_s, container, video_codec, "
                "audio_codec, pixel_format, taken_at, taken_at_source, "
                "latitude, longitude, camera, created_at "
                "FROM assets WHERE id = ?",
                (asset_id,),
            ).fetchone()
            print(f"Asset {asset[0]}:")
            print(f"  kind: {asset[2]}")
            print(f"  size: {asset[3]} bytes")
            print(f"  mime: {asset[4]}")
            if asset[2] == "photo":
                print(f"  size: {asset[5]}x{asset[6]}")
            else:
                print(f"  size: {asset[5]}x{asset[6]}")
                print(f"  duration: {asset[7]}s")
                print(f"  container: {asset[8]}")
                print(f"  video_codec: {asset[9]}")
                print(f"  audio_codec: {asset[10]}")
                print(f"  pixel_format: {asset[11]}")
            print(f"  taken_at: {asset[12]} ({asset[13]})")
            if asset[14] is not None:
                print(f"  location: {asset[14]}, {asset[15]}")
            if asset[16]:
                print(f"  camera: {asset[16]}")

            # Files
            files = conn.execute(
                "SELECT path, size_bytes, mtime_ns, last_seen_at, missing_since "
                "FROM files WHERE asset_id = ?",
                (asset_id,),
            ).fetchall()
            for fpath, fsize, mtime, seen, missing in files:
                print(f"  file: {fpath} ({fsize} bytes)")
                print(f"    mtime: {mtime}, last_seen: {seen}")
                if missing:
                    print(f"    missing_since: {missing}")

            # Previews
            previews = conn.execute(
                "SELECT frame, time_s, path FROM previews "
                "WHERE asset_id = ? ORDER BY frame",
                (asset_id,),
            ).fetchall()
            print(f"  previews: {len(previews)}")
            for frame, time_s, ppath in previews:
                print(f"    frame {frame}: {ppath}" +
                      (f" (time {time_s}s)" if time_s is not None else ""))

            # Embeddings count
            embed_count = conn.execute(
                "SELECT COUNT(*) FROM embeddings WHERE asset_id = ?",
                (asset_id,),
            ).fetchone()[0]
            print(f"  embeddings: {embed_count}")

            # Description
            desc = conn.execute(
                "SELECT model, prompt_version, caption, tags, visible_text, created_at "
                "FROM descriptions WHERE asset_id = ?",
                (asset_id,),
            ).fetchone()
            if desc:
                print(f"  description: {desc[2]}")
                print(f"  tags: {desc[3]}")
                if desc[4]:
                    print(f"  visible_text: {desc[4]}")

            # Stage status
            statuses = conn.execute(
                "SELECT stage, status, version, error, attempts, updated_at "
                "FROM stage_status WHERE asset_id = ?",
                (asset_id,),
            ).fetchall()
            for stage, status, version, error, attempts, updated in statuses:
                print(f"  stage {stage}: {status}" +
                      (f" (version={version})" if version else "") +
                      (f" (errors={attempts})" if attempts > 1 else ""))
                if error:
                    print(f"    error: {error}")

        return 0

    elif args.command == "search":
        root = pathlib.Path.cwd()
        try:
            settings = load(root)
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        data_dir = root / settings.data_dir
        db_path = data_dir / "mediahub.db"

        # Split input into words, quote each with doubled inner quotes
        words = args.words.split()
        quoted = []
        for w in words:
            quoted.append('"' + w.replace('"', '""') + '"')
        query = " ".join(quoted)

        with connection(db_path) as conn:
            cur = conn.execute(
                "SELECT rowid, caption FROM search "
                "WHERE search MATCH ? "
                "AND EXISTS ("
                "  SELECT 1 FROM files "
                "  WHERE files.asset_id = search.rowid "
                "  AND files.missing_since IS NULL"
                ") "
                "ORDER BY rank LIMIT 20",
                (query,),
            )
            results = cur.fetchall()

            for rowid, caption in results:
                file_cur = conn.execute(
                    "SELECT f.path FROM files f "
                    "WHERE f.asset_id = ? AND f.missing_since IS NULL "
                    "LIMIT 1",
                    (rowid,),
                )
                file_row = file_cur.fetchone()
                path = file_row[0] if file_row else "(missing)"
                print(f"{path}\n  {caption}")

        return 0

    elif args.command == "similar":
        from mediahub.embed import GemmaEmbedder, most_similar
        root = pathlib.Path.cwd()
        try:
            settings = load(root)
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        data_dir = root / settings.data_dir
        db_path = data_dir / "mediahub.db"
        embedder = GemmaEmbedder(settings.embed_model)
        query_vector = embedder.embed_text(args.words)
        with connection(db_path) as conn:
            results = most_similar(conn, settings.embed_model, query_vector)
        for path, score in results:
            print(f"{score:.4f}  {path}")
        return 0

    elif args.command == "cluster":
        root = pathlib.Path.cwd()
        try:
            settings = load(root)
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        data_dir = root / settings.data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        db_path = data_dir / "mediahub.db"

        init_db(db_path)

        with connection(db_path) as conn:
            n = run_cluster(conn, settings.embed_model, count=args.count)

        with connection(db_path) as conn:
            for row in conn.execute(
                "SELECT id, name, COUNT(cm.asset_id) FROM clusters c "
                "JOIN cluster_members cm ON cm.cluster_id = c.id "
                "GROUP BY c.id ORDER BY c.position"
            ):
                cid, name, count = row
                print(f"Group {cid} ({name}): {count} assets")

        return 0

    elif args.command == "faces":
        root = pathlib.Path.cwd()
        try:
            data_dir = root / load(root).data_dir
            db_path = data_dir / "mediahub.db"
            if not db_path.is_file():
                raise RuntimeError(f"{db_path} not found")
            if args.install:
                install_faces(data_dir)
            if not faces_installed(data_dir):
                raise RuntimeError("the face models are missing. Run: mediahub faces --install")
            init_db(db_path)
            with connection(db_path) as conn:
                done, failed = run_faces(conn, data_dir, None, FaceFinder)
            print(f"Faces: {done} items, errors: {failed}")
        except (RuntimeError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            print("\nFaces interrupted.", file=sys.stderr)
            return 1
        return 0

    elif args.command == "serve":
        try:
            port = args.port
        except (TypeError, ValueError):
            print("Error: bad port number", file=sys.stderr)
            return 1
        root = pathlib.Path.cwd()
        try:
            settings = load(root)
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        data_dir = root / settings.data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        db_path = data_dir / "mediahub.db"
        if not db_path.is_file():
            print(f"Error: {db_path} not found", file=sys.stderr)
            return 1

        init_db(db_path)
        from mediahub.assistant import Assistant
        from mediahub.server import make_server
        try:
            server = make_server(data_dir, port, Assistant(settings))
        except OSError:
            print(f"Error: port {port} is already in use", file=sys.stderr)
            return 1
        print(f"Open http://127.0.0.1:{port} in your browser. Press Ctrl+C to stop.", flush=True)

        def leave(*_: object) -> None:
            # Started through uv, this process gets the signal twice. The second one must not cut off the clean-up below.
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, leave)
        signal.signal(signal.SIGINT, leave)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.jobs.stop()
            server.caster.close()
            server.server_close()
        return 0

    else:
        parser.print_help()
        return 1


if __name__ == "__main__":
    sys.exit(main())
