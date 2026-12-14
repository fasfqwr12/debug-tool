from pathlib import Path
root = Path(r'e:\phase1\debug_toll\repo-dashboard')
server = root / 'backend' / 'server.py'
text = server.read_text(encoding='utf-8')
text = text.replace('    for key in ("category", "hidden"):\n        if key in patch:\n            item[key] = patch[key]', '    for key in ("category", "hidden", "pinned"):\n        if key in patch:\n            item[key] = patch[key]')
text = text.replace('    info["category"] = meta.get("category") or ("GitHub" if info.get("github") else "本地")\n    info["hidden"] = bool(meta.get("hidden", False))\n    now = int(time.time())', '    info["category"] = meta.get("category") or ("GitHub" if info.get("github") else "本地")\n    info["hidden"] = bool(meta.get("hidden", False))\n    info["pinned"] = bool(meta.get("pinned", False))\n    now = int(time.time())')
server.write_text(text, encoding='utf-8')

html = root / 'frontend' / 'index.html'
text = html.read_text(encoding='utf-8')
text = text.replace('  .repo-item:hover { background: var(--panel); border-color: var(--border); transform: translateY(-1px); box-shadow: 0 8px 18px rgba(15,23,42,.08); }\n  .repo-item.active { background: var(--active-bg); border-color: var(--accent); box-shadow: inset 4px 0 0 var(--accent), 0 8px 18px rgba(0,87,217,.12); }', '  .repo-item:hover { background: var(--panel); border-color: var(--border); transform: translateY(-1px); box-shadow: 0 8px 18px rgba(15,23,42,.08); }\n  .repo-item.pinned { border-color: rgba(0,87,217,.45); box-shadow: inset 0 0 0 1px rgba(0,87,217,.12); }\n  .repo-item.active { background: var(--active-bg); border-color: var(--accent); box-shadow: inset 4px 0 0 var(--accent), 0 8px 18px rgba(0,87,217,.12); }')
text = text.replace('  .badge.category { color: var(--accent); border-color: rgba(0,87,217,.35); background: rgba(0,87,217,.1); }\n  .badge.time { margin-left: auto; color: var(--muted); font-weight: 600; }', '  .badge.category { color: var(--accent); border-color: rgba(0,87,217,.35); background: rgba(0,87,217,.1); }\n  .badge.pinned { color: #fff; border-color: #f59e0b; background: #f59e0b; }\n  .badge.time { margin-left: auto; color: var(--muted); font-weight: 600; }')
html.write_text(text, encoding='utf-8')
