import json
import urllib.request

BASE = "http://127.0.0.1:8866"

d = json.load(urllib.request.urlopen(BASE + "/api/repos"))
print("repos:", len(d["repos"]))
for r in d["repos"]:
    print(f"  {r['name']} | {r['branch']} | dirty={r['dirty']} | {r['path']}")

if d["repos"]:
    p = next((r["path"] for r in d["repos"] if r["name"] == "unified-tool"), d["repos"][0]["path"])
    log = json.load(urllib.request.urlopen(BASE + "/api/log?path=" + urllib.parse.quote(p) + "&limit=3"))
    print("log of", p, "->", len(log["commits"]), "commits")
    for c in log["commits"]:
        print("   ", c["short"], c["msg"][:50])
    if log["commits"]:
        h = log["commits"][0]["hash"]
        det = json.load(urllib.request.urlopen(BASE + f"/api/commit?path={urllib.parse.quote(p)}&hash={h}"))
        print("commit detail: files =", len(det["files"]), ", patch bytes =", len(det["patch"]))
    wt = json.load(urllib.request.urlopen(BASE + "/api/worktree?path=" + urllib.parse.quote(p)))
    print("worktree: staged =", len(wt["staged"]), ", unstaged =", len(wt["unstaged"]), ", untracked =", len(wt["untracked"]))
