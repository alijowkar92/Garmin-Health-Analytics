import os
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE = Path(os.environ.get('GARMIN_ARCHIVE_DIR', str(Path.home() / 'Documents' / 'Garmin Evening Archive')))


def obj(x):
    return x if isinstance(x, dict) else {}


def rows(x):
    return x if isinstance(x, list) else []


def number(x, low=0, high=None):
    return type(x) in (int, float) and math.isfinite(x) and x >= low and (high is None or x <= high)


def gmt(x):
    if not isinstance(x, str):
        return None
    try:
        t = datetime.fromisoformat(x.replace('Z', '+00:00'))
        return int((t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp() * 1000)
    except (ValueError, OverflowError):
        return None


def clean_series(raw, low, high, cutoff, tz, day=None, cadence=None, freshness=False):
    vals = defaultdict(set)
    invalid = Counter()
    timestamps = set()
    for r in raw:
        if not isinstance(r, (list, tuple)) or len(r) < 2 or not number(r[0], 1):
            invalid['malformed'] += 1
            continue
        ts, v = r[:2]
        timestamps.add(ts)
        try:
            local = datetime.fromtimestamp(ts / 1000, tz)
        except (ValueError, OverflowError, OSError):
            invalid['bad_timestamp'] += 1
            continue
        if ts > cutoff:
            invalid['after_collection'] += 1
        elif day is not None and local.date().isoformat() != day:
            invalid['outside_date'] += 1
        elif not number(v, low, high):
            invalid[str(v)] += 1
        else:
            vals[ts].add(v)
    conflicts = sum(len(v) > 1 for v in vals.values())
    clean = [[ts, next(iter(v))] for ts, v in sorted(vals.items()) if len(v) == 1]
    q = {'raw': len(raw), 'unique_timestamps': len(timestamps), 'valid_unique': len(clean),
         'invalid_rows_by_reason': dict(invalid), 'conflicting_timestamps': conflicts,
         'nominal_interval_minutes': cadence,
         'first_valid': datetime.fromtimestamp(clean[0][0]/1000, tz).isoformat() if clean else None,
         'last_valid': datetime.fromtimestamp(clean[-1][0]/1000, tz).isoformat() if clean else None}
    if freshness:
        delay = (cutoff-clean[-1][0])/60000 if clean else None
        q['delay_minutes'] = round(delay, 1) if delay is not None else None
        q['freshness'] = ('NO_DATA' if delay is None else 'FRESH' if delay <= 15 else 'CAUTION' if delay <= 30 else 'STALE')
    return clean, q


def process(d, source):
    t = datetime.fromisoformat(d['collected_at'])
    if t.tzinfo is None:
        raise ValueError('collected_at needs timezone offset')
    day = d['date']
    cutoff = t.timestamp()*1000
    b = d.get('body_battery')
    if isinstance(b, list):
        b = next((x for x in b if isinstance(x, dict) and x.get('date') == day), {})
    b = obj(b)
    h = obj(d.get('hrv'))
    s = obj(obj(d.get('sleep')).get('dailySleepDTO'))
    a = obj(d.get('activity'))
    series, quality = {}, {}
    groups = [
        ('stress', rows(obj(d.get('stress')).get('stressValuesArray')), 0, 100, day, 3, True),
        ('heart_rate', rows(obj(d.get('heart_rate')).get('heartRateValues')), 1, 300, day, 2, True),
        ('body_battery', rows(b.get('bodyBatteryValuesArray')), 0, 100, day, 3, True),
        ('hrv', [[gmt(obj(x).get('readingTimeGMT')), obj(x).get('hrvValue')] for x in rows(h.get('hrvReadings'))], 1, None, None, 5, False),
        ('steps', [[gmt(obj(x).get('startGMT')), obj(x).get('steps')] for x in rows(d.get('steps'))], 0, None, day, 15, False),
    ]
    for name, raw, low, high, date_filter, cadence, fresh in groups:
        series[name], quality[name] = clean_series(raw, low, high, cutoff, t.tzinfo, date_filter, cadence, fresh)
    # Keep missing values as null, never substitute zero.
    def pick(o, fields):
        return {k: o.get(k) if number(o.get(k), 0, limit) else None for k, limit in fields.items()}
    sleep = pick(s, {'sleepTimeSeconds':86400,'deepSleepSeconds':86400,'lightSleepSeconds':86400,'remSleepSeconds':86400,'awakeSleepSeconds':86400,'averageSpO2Value':100,'averageRespirationValue':None})
    score = obj(obj(s.get('sleepScores')).get('overall')).get('value')
    sleep['sleepScore'] = score if number(score,0,100) else None
    durations = [sleep[k] for k in ('deepSleepSeconds','lightSleepSeconds','remSleepSeconds')]
    sleep['stage_sum_matches'] = sum(durations)==sleep['sleepTimeSeconds'] if all(v is not None for v in durations) and sleep['sleepTimeSeconds'] is not None else None
    hs = obj(h.get('hrvSummary'))
    hrv = pick(hs, {'weeklyAvg':None,'lastNightAvg':None,'lastNight5MinHigh':None})
    hrv['status'] = hs.get('status')
    hrv['baseline'] = pick(obj(hs.get('baseline')), {'lowUpper':None,'balancedLow':None,'balancedUpper':None})
    activity = pick(a, {'totalSteps':None,'totalDistanceMeters':None,'totalKilocalories':None,'activeKilocalories':None,'activeSeconds':86400,'sedentarySeconds':86400,'restingHeartRate':300})
    activity['step_sum'] = sum(v for _,v in series['steps']) if series['steps'] else None
    activity['step_sum_matches'] = activity['step_sum']==activity['totalSteps'] if activity['step_sum'] is not None and activity['totalSteps'] is not None else None
    return {'schema_version':1,'date':day,'collected_at':t.isoformat(),'source':source,'processed_at':datetime.now().astimezone().isoformat(),'series':series,'quality':quality,'sleep':sleep,'hrv_summary':hrv,'activity':activity,'notes':['Freshness is sample age at collection, not device sync time.','Freshness thresholds 15/30 minutes are project settings.','Numeric filters are software checks, not clinical thresholds.','Series contain only accepted samples; gaps are not filled.','Sleep HRV may span midnight.','Local times use the collection UTC offset; DST transition days require separate validation.']}


def main():
    if len(sys.argv)>1:
        p=ARCHIVE / sys.argv[1]
    else:
        day=datetime.now().astimezone().date().isoformat()
        candidates=sorted(ARCHIVE.glob(day+'_Evening_*.json'))
        if not candidates:
            raise SystemExit('NO RAW FILE FOR TODAY')
        p=candidates[-1]
    d=json.loads(p.read_text(encoding='utf-8'))
    result=process(d,p.name)
    f=p.with_name('Processed_'+p.name)
    tmp=f.with_suffix('.tmp')
    tmp.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')
    tmp.replace(f)
    for k,q in result['quality'].items():
        print(k.upper()+':',q['valid_unique'],'valid',q.get('freshness',''),q.get('delay_minutes',''))
    print('SLEEP MATCH:',result['sleep']['stage_sum_matches'])
    print('STEPS MATCH:',result['activity']['step_sum_matches'])
    print('PROCESSED FILE SAVED:',f.is_file())
    print('FILE:',f.name)

if __name__=='__main__':
    main()
