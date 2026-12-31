# Review of milestone 1

The schema is right. The scan has bugs that the current tests do not catch. Items 1 to 4 were confirmed by running the code. For each item, write a test that fails first, then fix the code.

1. **An unreadable subdirectory marks its files as missing.** `os.walk` hides directory errors unless it is given `onerror`, and `walk_failed` is never set. Record every directory error, set `scan_failed`, and skip the whole missing step. Also skip it when a file cannot be read or `stat` fails. Test: scan a subdirectory with a file in it, `chmod 000` the subdirectory, scan again, and check that `missing_since` is still NULL and `scan_failed` is true. The current test never scans the file before blocking the directory, so it proves nothing.
2. **Every file is fingerprinted on every scan.** Compare path, size and modification time with the database first, and fingerprint only new or changed files. Test: count calls to `_fingerprint` on an unchanged second scan and expect 0.
3. **A file that returns with its old modification time stays missing.** The "unchanged" branch skips clearing `missing_since`. It must clear it and update `last_seen_at`. Test: move a file out of the directory, scan, move it back, scan.
4. **The command fails on a new project** because `data/` does not exist. Create `data_dir` before opening the database. Test the command itself through `main([...])`.
5. **`_fingerprint` loads whole videos into memory.** Use `seek` and read only the three 1 MiB blocks. Test with a file over 3 MiB that the blocks used are the right ones.
6. **An interrupted scan loses everything**, because the only commit is at the end. Commit at least every 100 files as you go. Do the missing step last. Test: raise `KeyboardInterrupt` partway, and check that earlier files are kept and nothing is marked missing.
7. **The command ignores `mediahub.toml`.** Load settings in `cli.py` and use `data_dir` for the database path.
8. **The network volume check does not work.** `statvfs` does not return a file system name, and every failure counts as local. On macOS, read the output of `/sbin/mount`, find the longest mount point that contains the path, and refuse `smbfs`, `nfs`, `afpfs` and `webdav`. If `data_dir` does not exist yet, check its nearest existing parent. Test the parsing with sample `mount` output.
9. **Missing files are matched by the `root` column**, so scanning a folder inside an earlier root misses deletions. Consider every row whose path is inside the scanned directory. Compare path parts, so `/a/b` does not match `/a/bc`.
10. Store times in UTC, ISO 8601, with the offset. Remove the unused `now`, the unused `limit` parameter of `scan`, and the `tomli` dependency, which Python 3.12 does not need.

Commands that are not built yet must exit with an error status, not 0.
