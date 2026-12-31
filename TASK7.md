# Phase 2, step 1: grouping

Read AGENTS.md and the "Technology" and "Grouping" sections of PHASE2.md. Do these in order, one small edit at a time. Write each test on its own and run it before the next.

1. `db.py`: add the two tables and the index, and set `SCHEMA_VERSION = 2`. `init_db` on an existing phase 1 database must add them and keep every row. Test: create a database, drop the two tables, set `user_version` to 1, add an asset, run `init_db`, and check that the asset is still there, the tables exist and the version is 2.
2. `src/mediahub/cluster.py`:
   - `group_count(n) -> int`
   - `make_groups(vectors, count) -> labels` (numpy array). One vector gives one group. `count` is never more than the number of vectors.
   - `name_group(member_tags, all_tag_counts, total) -> str`. `member_tags` is a list of tag lists.
   - `run_cluster(conn, embed_model, count=None) -> int`: reads the vectors and tags, computes everything first, then replaces both tables in one transaction. Returns the number of groups. No vectors gives 0 and empties both tables.
3. `mediahub cluster [--count N]` runs `init_db`, then `run_cluster`, and prints each group's size and name. `mediahub ingest` runs it at the end, after describe.
4. Tests in `tests/test_cluster.py`, with small made-up vectors (three clear directions with a little noise from `np.random.default_rng(0)`): three groups found, every asset in exactly one group, closest member first, largest group first, the expected names, an asset whose files are missing left out, a second run giving the same result, and an error during the write leaving the old groups in place.
5. Run the full suite, then `uv run mediahub cluster` on the real database. Show its output.
6. Commit locally with the message `Add grouping of similar media`. Never push.

Then stop.
