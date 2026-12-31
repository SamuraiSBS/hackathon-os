#!/usr/bin/env python3
"""Read-only, deliberately partial Next.js App Router inventory."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys

LIMITATION = ('Автообнаружение не определяет все состояния, пользовательские пути, '
              'зависимости, динамические значения, интерактивность и визуальное соответствие; '
              'параллельные и перехватывающие маршруты требуют ручной проверки.')


def safe_source(root, value):
    if not isinstance(value, str) or not value or '\\' in value:
        raise ValueError(f'Некорректный path: {value!r}')
    parts = PurePosixPath(value)
    if parts.is_absolute() or any(p in ('', '.', '..') for p in value.split('/')):
        raise ValueError(f'Некорректный path: {value!r}')
    current = root
    for part in parts.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f'Symlink запрещён в path: {value!r}')
    if not current.resolve().is_relative_to(root):
        raise ValueError(f'Path вне проекта: {value!r}')
    return current


def pages(app):
    def raise_error(exc):
        raise exc
    for base, dirs, files in os.walk(app, onerror=raise_error, followlinks=False):
        parent = Path(base)
        dirs[:] = [name for name in dirs if not name.startswith('_')]
        for name in dirs:
            if (parent/name).is_symlink():
                raise ValueError('Symlink каталога не позволяет подтвердить полный обход маршрутов')
        for name in files:
            if name in ('page.js', 'page.jsx', 'page.ts', 'page.tsx'):
                yield parent/name


def inventory(root):
    # Next.js prefers a root app tree over src/app. Never descend through linked roots.
    top = root / 'app'
    candidate = top if top.is_symlink() or top.is_dir() else safe_source(root, 'src/app')
    if candidate.is_symlink():
        raise ValueError('Нужен каталог app без символической ссылки.')
    app_roots = [candidate] if candidate.is_dir() else []
    if not app_roots:
        raise ValueError('Стек не поддерживается: не найден Next.js App Router (app или src/app).')
    routes, skipped = [], []
    for app in app_roots:
        for path in sorted(pages(app)):
            relative = path.relative_to(root).as_posix()
            safe_source(root, relative)
            if not path.is_file():
                continue
            segments = path.relative_to(app).parts[:-1]
            if any(s.startswith('_') for s in segments):
                continue
            if any(s.startswith('@') or s.startswith('(.)') or s.startswith('(..)') or s.startswith('(...)') for s in segments):
                skipped.append(relative)
                continue
            url = [re.sub(r'^%5[Ff]', '_', s) for s in segments if not (s.startswith('(') and s.endswith(')'))]
            routes.append({'route': '/' + '/'.join(url), 'source': relative})
    routes.sort(key=lambda r: (r['route'], r['source']))
    return routes, sorted(skipped)


def compare(root, routes, data):
    if not isinstance(data, dict) or type(data.get('version')) is not int or data.get('version') != 1 or not isinstance(data.get('screens'), list) or not isinstance(data.get('baseline'), dict):
        raise ValueError('Манифест должен содержать version: 1, screens: массив и baseline: объект.')
    sources, route_sources, explicit_routes = [], [], []
    for screen in data['screens']:
        if not isinstance(screen, dict) or not isinstance(screen.get('id'), str) or not screen['id'].strip():
            raise ValueError('У каждого экрана должен быть непустой id и source.')
        safe_source(root, screen.get('source'))
        sources.append(screen['source'])
        route = screen.get('route_source', screen['source'])
        safe_source(root, route)
        route_sources.append(route)
        if 'route_source' in screen:
            explicit_routes.append(route)
    if len({s['id'] for s in data['screens']}) != len(sources):
        raise ValueError('Повторяющийся id в screens.')
    actual = {r['source'] for r in routes}
    unknown = {source for source in sources if not safe_source(root, source).is_file()}
    result = {'unmapped_routes': sorted(actual - set(route_sources)),
              'unknown_screen_sources': sorted(unknown),
              'unknown_route_sources': sorted(set(explicit_routes) - actual),
              'changed_sources': [], 'unchanged_sources': [], 'missing_sources': [],
              'missing_baselines': sorted((set(sources) | (set(route_sources) & actual)) - set(data['baseline']))}
    for source, expected in sorted(data['baseline'].items()):
        path = safe_source(root, source)
        if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected):
            raise ValueError(f'Неверный SHA-256 для {source}')
        if not path.is_file():
            result['missing_sources'].append(source)
        elif hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            result['changed_sources'].append(source)
        else:
            result['unchanged_sources'].append(source)
    return result


def main():
    parser = argparse.ArgumentParser(description='Read-only инвентаризация Next.js App Router')
    parser.add_argument('project', type=Path)
    parser.add_argument('--manifest', type=Path)
    args = parser.parse_args()
    try:
        root = args.project.resolve(strict=True)
        if not root.is_dir():
            raise ValueError('Project должен быть каталогом.')
        routes, skipped = inventory(root)
        report = {'version': 1, 'limitation': LIMITATION, 'routes': routes, 'manual_review_routes': skipped}
        status = 0
        if args.manifest:
            data = json.loads(args.manifest.read_text(encoding='utf-8'))
            comparison = compare(root, routes, data)
            report.update(comparison)
            if any(comparison[k] for k in ('unmapped_routes', 'unknown_screen_sources', 'unknown_route_sources', 'changed_sources', 'missing_sources', 'missing_baselines')):
                status = 1
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return status
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f'Ошибка: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
