#!/usr/bin/env python3
"""Agent proposal tools: CLI or stdio MCP. Uses a scoped agent token, never the owner token.

TEAM_IDEAS_URL=http://127.0.0.1:8788 TEAM_IDEAS_PROFILE=harbor
TEAM_IDEAS_TOKEN_FILE=/private/path/token python3 office-ideas-tools.py --mcp
CLI: office-ideas-tools.py directory|inbox|show ID|suggest|respond ID|revise ID
Mutations read JSON from stdin; responses/revisions include the latest revision.
"""
import argparse
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

FIELDS = ('recipient', 'project', 'title', 'observation', 'proposal', 'benefit', 'experiment', 'uncertainties')


def call_tool(name, args):
    profile = os.environ.get('TEAM_IDEAS_PROFILE', '')
    token_file = os.environ.get('TEAM_IDEAS_TOKEN_FILE', '')
    if not profile or not token_file:
        raise ValueError('TEAM_IDEAS_PROFILE and TEAM_IDEAS_TOKEN_FILE are required')
    token = Path(token_file).read_text().strip()
    root = os.environ.get('TEAM_IDEAS_URL', 'http://127.0.0.1:8788').rstrip('/')
    path, data = '/office/ideas', None
    if name == 'idea_directory':
        path += '/directory'
    elif name == 'list_idea_inbox':
        path += '?profile=' + quote(profile)
    elif name == 'show_idea':
        path += '/' + quote(args['id'], safe='')
    elif name == 'suggest_idea':
        data = {k: args[k] for k in FIELDS if k in args}
        data.update(author=profile, evidence=args.get('evidence', []))
    elif name in {'respond_to_idea', 'revise_idea', 'request_idea_review'}:
        path += '/' + quote(args['id'], safe='') + '/actions'
        data = {k: args[k] for k in ('revision', 'text', 'stance', 'evidence', 'proposal', 'experiment') if k in args}
        data.update(actor=profile, action={'respond_to_idea': 'respond', 'revise_idea': 'revise',
                                         'request_idea_review': 'request_review'}[name])
    else:
        raise ValueError('unknown tool')
    request = Request(root + path, data=json.dumps(data).encode() if data is not None else None,
                      headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=40) as response:
            return json.loads(response.read(1024 * 1024))
    except HTTPError as exc:
        return json.loads(exc.read(65536))


def tools():
    string = {'type': 'string'}
    revision = {'type': 'integer', 'minimum': 1}
    sources = {'type': 'array', 'items': string, 'maxItems': 10}
    def spec(name, description, properties, required):
        return {'name': name, 'description': description, 'inputSchema': {
            'type': 'object', 'properties': properties, 'required': required, 'additionalProperties': False}}
    return [
        spec('idea_directory', 'Find colleagues and project ownership before suggesting an improvement.', {}, []),
        spec('list_idea_inbox', 'Read your received and sent improvement suggestions. No model calls.', {}, []),
        spec('show_idea', 'Read a proposal and its current revision before replying.', {'id': string}, ['id']),
        spec('suggest_idea', 'Send an evidence-backed suggestion to one colleague. Does not start work.',
             {**{k: string for k in FIELDS}, 'evidence': sources}, [k for k in FIELDS if k != 'uncertainties']),
        spec('respond_to_idea', 'Respond once to a received active proposal; record objections and uncertainty.',
             {'id': string, 'revision': revision, 'text': string, 'stance': {'type': 'string',
              'enum': ['support', 'challenge', 'question', 'alternative', 'decline']}, 'evidence': sources},
             ['id', 'revision', 'text', 'stance']),
        spec('revise_idea', 'Revise your proposal once after peer feedback.',
             {'id': string, 'revision': revision, 'text': string, 'proposal': string, 'experiment': string},
             ['id', 'revision', 'text', 'proposal', 'experiment']),
        spec('request_idea_review', 'Queue a bounded model review when your colleague is unavailable. Subject to daily capacity.',
             {'id': string, 'revision': revision}, ['id', 'revision']),
    ]


def mcp():
    for line in sys.stdin:
        request = None
        try:
            request = json.loads(line)
            method, params = request.get('method'), request.get('params', {})
            if 'id' not in request:
                continue
            if method == 'initialize':
                result = {'protocolVersion': params.get('protocolVersion', '2024-11-05'),
                          'capabilities': {'tools': {}}, 'serverInfo': {'name': 'team-office-ideas', 'version': '1.0.0'}}
            elif method == 'ping':
                result = {}
            elif method == 'tools/list':
                result = {'tools': tools()}
            elif method == 'tools/call':
                try:
                    value = call_tool(params['name'], params.get('arguments', {}))
                    result = {'content': [{'type': 'text', 'text': json.dumps(value)}], 'isError': value.get('ok') is False}
                except Exception as exc:
                    result = {'content': [{'type': 'text', 'text': str(exc)}], 'isError': True}
            else:
                print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'error': {'code': -32601, 'message': 'Method not found'}}), flush=True)
                continue
            print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': result}), flush=True)
        except Exception:
            print(json.dumps({'jsonrpc': '2.0', 'id': request.get('id') if isinstance(request, dict) else None,
                              'error': {'code': -32700, 'message': 'Invalid request'}}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mcp', action='store_true')
    parser.add_argument('command', nargs='?', choices=['directory', 'inbox', 'show', 'suggest', 'respond', 'revise', 'request-review'])
    parser.add_argument('id', nargs='?')
    args = parser.parse_args()
    if args.mcp:
        return mcp()
    names = {'directory': 'idea_directory', 'inbox': 'list_idea_inbox', 'show': 'show_idea',
             'suggest': 'suggest_idea', 'respond': 'respond_to_idea', 'revise': 'revise_idea', 'request-review': 'request_idea_review'}
    if not args.command:
        parser.error('a command or --mcp is required')
    data = json.load(sys.stdin) if args.command in {'suggest', 'respond', 'revise', 'request-review'} else {}
    if args.id:
        data['id'] = args.id
    result = call_tool(names[args.command], data)
    print(json.dumps(result, indent=2))
    if result.get('ok') is False:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
