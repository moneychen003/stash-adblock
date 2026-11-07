"""Prepare upstream-only releases without automatically importing new rewrite code."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher, unified_diff
from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import yaml

from compile_fmz import ROOT, active_statements


FMZ = 'fmz200/wool_scripts', 'QuantumultX/rewrite/rewrite.snippet'
AWA = 'TG-Twilight/AWAvenue-Ads-Rule', 'Filters/AWAvenue-Ads-Rule-Clash-Classical-Only.Ads.yaml'
SOURCE_PATHS = {'fmz': 'sources/upstream/fmz-rewrite.snippet', 'awa': 'sources/upstream/awa-ads.yaml'}
POLICY_PATHS = ['sources/fmz-policy.json', 'sources/fmz-script-policy.json']
LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
HOST = re.compile(rf'(?:{LABEL}\.)+[a-z]{{2,63}}', re.ASCII)
FMZ_DOMAIN = re.compile(r'(?:domain|host)\s*,\s*([^,\s]+)\s*,\s*reject', re.I)


class ReviewRequired(ValueError):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load(path):
    return json.loads((ROOT / path).read_text())


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def fetch(url, *, api=False):
    req = Request(url, headers={'User-Agent': 'stash-adblock-upstream-sync'})
    if api:
        req.add_header('Accept', 'application/vnd.github+json')
        if os.environ.get('GH_TOKEN'):
            req.add_unredirected_header('Authorization', 'Bearer ' + os.environ['GH_TOKEN'])
    with urlopen(req, timeout=25) as response:
        data = response.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError('Upstream input exceeds size limit')
    return data


def latest(source):
    repo, path = source
    query = urlencode({'path': path, 'per_page': 1})
    rows = json.loads(fetch(f'https://api.github.com/repos/{repo}/commits?{query}', api=True))
    sha = rows[0]['sha']
    if not re.fullmatch(r'[0-9a-f]{40}', sha):
        raise ValueError('Invalid GitHub commit identifier')
    url = f'https://raw.githubusercontent.com/{repo}/{sha}/{path}'
    return sha, url, fetch(url)


def safe_domain(text, source):
    match = FMZ_DOMAIN.fullmatch(text) if source == 'fmz' else re.fullmatch(r'DOMAIN,([^,\s]+)', text)
    if not match or not HOST.fullmatch(match[1].lower()) or len(match[1]) > 253:
        raise ReviewRequired('涉及非精确域名规则（如改写、脚本、通配或后缀），需要审核')
    return match[1].lower()


def protected_host(host, protected):
    # New automatic rejects may not intercept existing HTTPS processing or DIRECT exceptions.
    for target in protected:
        name = target.lower().split(':', 1)[0].rstrip('.')
        if fnmatchcase(host, name) or (name.startswith('*.') and host == name[2:]):
            return True
    return False


def checked_diff(old, new, source, protected, line=lambda item: item):
    matcher = SequenceMatcher(a=old, b=new, autojunk=False)
    removed, added = [], []
    for tag, i, j, k, l in matcher.get_opcodes():
        if tag != 'equal':
            removed.extend(old[i:j])
            added.extend(new[k:l])
    if len(added) + len(removed) > min(100, len(old) // 5):
        raise ReviewRequired('变动超过自动发布阈值，需要审核')
    for item in removed:
        safe_domain(line(item), source)
    for item in added:
        if protected_host(safe_domain(line(item), source), protected):
            raise ReviewRequired('新增拦截命中现有 HTTPS 改写域名或直连例外，需要审核')
    return matcher, len(added), len(removed)


def fmz_plan(before, after, policies, protected):
    old, old_hosts = active_statements(before.decode())
    new, new_hosts = active_statements(after.decode())
    if old_hosts != new_hosts:
        raise ReviewRequired('MitM 主机清单变化，需要审核')
    old_keys, new_keys = [[(r['section'], r['source']) for r in rows] for rows in (old, new)]
    matcher, added, removed = checked_diff(old_keys, new_keys, 'fmz', protected, lambda row: row[1])
    if not (added or removed):
        return 0, 0, []
    line_map = {old[i+n]['line']: new[j+n] for i, j, size in matcher.get_matching_blocks() for n in range(size)}
    old_counts, new_counts = Counter(old_keys), Counter(new_keys)
    for policy in policies:
        for key in ('excluded', 'exclusions', 'replacements'):
            for item in policy.get(key, []):
                row = line_map.get(item['line'])
                if not row or row['source'] != item['source']:
                    raise ReviewRequired('有人工审核的 fmz 条目移动或变更，无法安全保留其处理决定')
                identifier = row['section'], row['source']
                if old_counts[identifier] != new_counts[identifier]:
                    raise ReviewRequired('有人工审核的重复 fmz 条目数量变化，需要审核')
                item['line'] = row['line']
        policy['source_sha256'] = digest(after)
    return added, removed, policies


def awa_rules(data):
    obj = yaml.safe_load(data)
    if not isinstance(obj, dict) or set(obj) != {'payload'}:
        raise ReviewRequired('AWA 文件结构变化，需要审核')
    rules = obj['payload']
    if not isinstance(rules, list) or not rules or not all(isinstance(rule, str) for rule in rules):
        raise ReviewRequired('AWA 规则列表无效，需要审核')
    return rules


def next_version(current, now):
    y, m, d, number = map(int, current.split('.'))
    old_date = f'{y:04d}.{m:02d}.{d:02d}'
    today = now.astimezone(timezone(timedelta(hours=8))).strftime('%Y.%m.%d')
    return f'{today}.1' if today > old_date else f'{old_date}.{number + 1}'


def prepare(snapshots, out, now):
    out.mkdir(parents=True, exist_ok=True)
    current = load('sources/version.json')
    awa = load('sources/upstream/awa-source.json')
    config = load('sources/config.json')
    protected = config['http']['mitm'] + [r.split(',')[1] for r in config['rules'] if r.endswith(',DIRECT')]
    updates, report = {}, {}
    for source, (sha, url, new) in snapshots.items():
        path = SOURCE_PATHS[source]
        old = (ROOT / path).read_bytes()
        expected = current['upstream_sha256'] if source == 'fmz' else awa['sha256']
        if digest(old) != expected:
            raise ValueError(f'Local {source} snapshot does not match its lock')
        record = report[source] = {'commit': sha, 'url': url, 'status': 'unchanged'}
        if old == new:
            continue
        try:
            delta = unified_diff(old.decode().splitlines(True), new.decode().splitlines(True),
                                 fromfile=path, tofile=f'{path}@{sha[:12]}')
            (out / f'{source}-upstream.diff').write_text(''.join(delta))
            if source == 'fmz':
                added, removed, extra = fmz_plan(old, new, [load(p) for p in POLICY_PATHS], protected)
            else:
                extra = awa_rules(new)
                _, added, removed = checked_diff(awa_rules(old), extra, 'awa', protected)
        except (ReviewRequired, UnicodeError, yaml.YAMLError) as error:
            record.update(status='review', reason=str(error) if isinstance(error, ReviewRequired) else '无法解析上游文件')
            continue
        if not (added or removed):
            record['status'] = 'metadata-only'
            continue
        record.update(status='candidate', added=added, removed=removed)
        updates[source] = (new, extra)

    if not updates:
        return {'candidate': False, 'sources': report}

    old_fmz = current['upstream_commit']
    version = current['version'] = next_version(current['version'], now)
    for source, (data, extra) in updates.items():
        (ROOT / SOURCE_PATHS[source]).write_bytes(data)
        if source == 'fmz':
            current.update(upstream_commit=report[source]['commit'], upstream_sha256=digest(data))
            for path, policy in zip(POLICY_PATHS, extra):
                save(ROOT / path, policy)
            third_party = ROOT / 'THIRD_PARTY.md'
            text = third_party.read_text()
            if text.count('/blob/' + old_fmz + '/') != 1:
                raise ValueError('Unable to update the fmz source attribution link')
            third_party.write_text(text.replace('/blob/' + old_fmz + '/', '/blob/' + report[source]['commit'] + '/'))
        else:
            awa.update(url=report[source]['url'], sha256=digest(data), rules=len(extra))
            save(ROOT / 'sources/upstream/awa-source.json', awa)
    save(ROOT / 'sources/version.json', current)
    changelog = ROOT / 'CHANGELOG.md'
    header, sep, history = changelog.read_text().partition('\n\n')
    if not sep:
        raise ValueError('Invalid changelog header')
    release = [f'## {version}（上游域名规则同步）', '']
    for source in updates:
        row = report[source]
        release.append(f"- {source}: `{row['commit'][:12]}`，新增 {row['added']}、移除 {row['removed']} 条精确域名规则。")
    release.append('- 通过双端构建、规则检查与脚本样例；未做对应广告位的实机验收。')
    changelog.write_text(header + sep + '\n'.join(release) + '\n\n' + history)
    return {'candidate': True, 'version': version, 'sources': report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path, help='Report directory outside the repository')
    args = parser.parse_args()
    if args.out.resolve().is_relative_to(ROOT):
        parser.error('--out must be outside the repository')
    with ThreadPoolExecutor(max_workers=2) as pool:
        fmz, awa = pool.map(latest, [FMZ, AWA])
    result = prepare({'fmz': fmz, 'awa': awa}, args.out, datetime.now(timezone.utc))
    save(args.out / 'status.json', result)
    rows = ['## 上游去广告规则检查', '']
    for name, source in result['sources'].items():
        states = {'unchanged': '内容一致', 'metadata-only': '仅元数据差异', 'review': '需要审核', 'candidate': '已生成候选'}
        rows.append(f"- {name} `{source['commit'][:12]}`：{states[source['status']]}。" + source.get('reason', ''))
    if not result['candidate']:
        rows.append('- 没有可自动发布的变更。')
    summary = '\n'.join(rows) + '\n'
    print(summary)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as stream:
            stream.write(summary)


if __name__ == '__main__':
    main()
