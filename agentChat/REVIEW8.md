# Grouping: corrections

Do these in order, one small edit at a time, and run the related test after each.

1. `cli.py` uses `init_db` in the `cluster` command but never imports it, so the command crashes. Import it from `mediahub.db`. Add a test that runs `main(["cluster"])` in a temporary folder with a small database, and checks status 0.
2. `make_groups`: start with `count = max(1, min(count, n))`. Test: 3 vectors with `count=10` give 3 groups.
3. `name_group` is wrong. It compares a tag only with its own group, so a tag that every picture in the group has scores 0. `all_tag_counts` must be counted over **all** assets, and `total` is the number of **all** assets. Replace the function's body with this:

   ```python
   size = len(member_tags)
   in_group = Counter(t for tags in member_tags for t in set(tags))
   scores = {
       t: (n / size) * math.log(total / all_tag_counts[t])
       for t, n in in_group.items()
       if n > 1 or size == 1
   }
   best = sorted((t for t in scores if scores[t] > 0), key=lambda t: (-scores[t], t))[:2]
   return ", ".join(best) or "Other"
   ```

   In `run_cluster`, count each tag once per asset over all assets, once, before the loop over groups, and pass that and `len(asset_ids)`. Correct the docstring. Fix the names test: a tag in every picture of one group and nowhere else must come first in that group's name, and a tag that all assets have must not appear.
4. `run_cluster`: `asset_ids.index(aid)` in a loop is slow for many files. Make a dictionary from asset id to row number once. Read all tags with one query. Move `import json` to the top.
5. Run the full suite.
6. Run `uv run mediahub cluster` on the real database and show **all** of its output. This was skipped before. Then run `sqlite3 data/mediahub.db "select count(*) from cluster_members"`. It must print 972.
7. Commit locally with the message `Fix group names and cluster command`. Never push.

Then stop.
