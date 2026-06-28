# -*- coding: utf-8 -*-
from __future__ import annotations
import json
from pathlib import Path
from datetime import datetime

BASE = Path(__file__).resolve().parent
DATA = BASE / 'data'
STATE = DATA / 'ai_auto_trader_state.json'
HB = DATA / 'ai_auto_worker_heartbeat.json'
LOG = DATA / 'ai_auto_worker_log.csv'
LOCK = DATA / 'ai_auto_worker.lock'

def read_json(p):
    try:
        return json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}
    except Exception as e:
        return {'_error': str(e)}

def parse_time(s):
    try:
        return datetime.strptime(str(s), '%Y-%m-%d %H:%M:%S')
    except Exception:
        return None

print('='*70)
print('JZL AI Worker Status')
print('='*70)
state = read_json(STATE)
hb = read_json(HB)
print('state file:', STATE)
print('running:', state.get('running'))
print('selected_codes:', state.get('selected_codes'))
print('strategy_id:', state.get('strategy_id'))
print('updated_at:', state.get('updated_at'))
print('-'*70)
print('heartbeat file:', HB)
print('pid:', hb.get('pid'))
print('time:', hb.get('time'))
print('status:', hb.get('status'))
print('message:', hb.get('message'))
t = parse_time(hb.get('time'))
if t:
    age = (datetime.now() - t).total_seconds()
    print('heartbeat age seconds:', int(age))
print('-'*70)
print('lock exists:', LOCK.exists())
if LOCK.exists():
    try:
        print('lock content:', LOCK.read_text(encoding='utf-8', errors='ignore')[:300])
    except Exception as e:
        print('lock read error:', e)
print('-'*70)
print('last 10 log lines:')
if LOG.exists():
    lines = LOG.read_text(encoding='utf-8-sig', errors='ignore').splitlines()[-10:]
    for line in lines:
        print(line)
else:
    print('no log file')
print('='*70)
