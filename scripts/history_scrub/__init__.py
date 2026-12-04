"""History-rewrite readiness tools (rec-5843): what the cutover (rec-5844) runs and what keeps old SHAs readable.

- commit_map: the one reader of config/history_scrub/commit-map.txt (old SHA to new SHA, read at origin/main only) and
  its build subcommand; identity until the map exists.
- rules: the rewrite rule set in git-filter-repo replace-text syntax, shared by scan and verify.
- scan: branch or all-ref scan for the rule set's categories; prints categories and locations, never a value.
- verify: equality proof of a rewrite (original and rewritten differ only by the rules), writing the map.
"""
