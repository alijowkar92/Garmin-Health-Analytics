import os
"""P02 Analyst v1.4 (v1.3 filename for installed shortcuts): separate data quality from report delivery; local-only."""
import argparse
import copy
import json
import math
import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from statistics import mean

ARCHIVE = Path(os.environ.get('GARMIN_ARCHIVE_DIR', str(Path.home() / 'Documents' / 'Garmin Evening Archive')))
PATTERN = re.compile(r'Processed_(\d{4}-\d{2}-\d{2})_Evening_\d{6}\.json')
ANALYSIS_PATTERN = re.compile(r'Analysis_(\d{4}-\d{2}-\d{2})_Evening_\d{6}\.json')
VERSION = '1.4'
INTERVALS = {'stress': 3, 'heart_rate': 2, 'body_battery': 3, 'steps': 15}
MIN_COVERAGE = 0.70
SLEEP_STAGE_TOLERANCE_SECONDS = 60


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def rounded(x):
    return round(x, 2) if number(x) else None


def load(path):
    d = json.loads(path.read_text(encoding='utf-8'))
    m = PATTERN.fullmatch(path.name)
    if not m or d.get('date') != m.group(1):
        raise ValueError('FILE DATE MISMATCH')
    stamp = datetime.fromisoformat(d['collected_at'])
    if stamp.tzinfo is None or stamp.date().isoformat() != d['date']:
        raise ValueError('COLLECTION DATE OR TIMEZONE INVALID')
    raw_name = path.name[len('Processed_'):]
    if d.get('source') != raw_name:
        raise ValueError('SOURCE NAME MISMATCH')
    raw_path = path.with_name(raw_name)
    raw = json.loads(raw_path.read_text(encoding='utf-8'))
    if raw.get('date') != d['date'] or raw.get('collected_at') != d['collected_at']:
        raise ValueError('RAW SOURCE MISMATCH')
    return d, raw, stamp


def clock(day, text, tz):
    return datetime.combine(day, time.fromisoformat(text), tzinfo=tz)


def wake_time(raw, day, tz):
    h = raw.get('hrv') or {}
    s = (raw.get('sleep') or {}).get('dailySleepDTO') or {}
    def parse(value):
        try:
            if number(value):
                result = datetime.fromtimestamp(value / 1000, timezone.utc)
            elif isinstance(value, str):
                result = datetime.fromisoformat(value.replace('Z', '+00:00'))
                if result.tzinfo is None:
                    result = result.replace(tzinfo=timezone.utc)
            else:
                return None
            result = result.astimezone(tz)
            return result if result.date() == day else None
        except (ValueError, OverflowError, OSError):
            return None
    h_end = parse(h.get('sleepEndTimestampGMT'))
    s_end = parse(s.get('sleepEndTimestampGMT'))
    if s.get('calendarDate') not in (None, day.isoformat()):
        return None, 'sleep date mismatch'
    if s.get('sleepWindowConfirmed') is False:
        return None, 'sleep window not confirmed by Garmin'
    if h_end and s_end and abs((h_end-s_end).total_seconds()) > 60:
        return None, 'conflicting Garmin sleep end timestamps'
    if s_end:
        return s_end, 'Garmin dailySleepDTO sleep end (estimated wake)'
    if h_end:
        return h_end, 'Garmin HRV sleep end (estimated wake)'
    return None, 'wake time unavailable'


def day_zone(day, stamp):
    # Prefer IANA rules; fixed-offset fallback is explicitly flagged.
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo('Europe/Berlin')
        if stamp.astimezone(tz).utcoffset() != stamp.utcoffset():
            raise ValueError('unexpected collection offset')
        if clock(day, '00:00', tz).utcoffset() != clock(day, '23:59', tz).utcoffset():
            raise ValueError('DST transition day requires separate validation')
        return tz, 'Europe/Berlin'
    except (ImportError, KeyError):
        # Berlin transition dates: last Sunday in March or October.
        if day.month in (3, 10) and day.weekday() == 6 and day.day >= 25:
            raise ValueError('DST transition day requires separate validation')
        return stamp.tzinfo, 'fixed collection offset; IANA timezone unavailable'


def series(d, key, start, end):
    lo, hi = start.timestamp() * 1000, end.timestamp() * 1000
    ranges = {'stress': (0,100), 'heart_rate': (1,300), 'body_battery': (0,100), 'steps': (0, float('inf'))}
    low, high = ranges[key]
    grouped = {}
    for row in (d.get('series') or {}).get(key, []) or []:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        t, v = row[:2]
        if not number(t) or not number(v) or not low <= v <= high:
            continue
        if key == 'steps' and (type(v) != int or t + 15*60000 > hi):
            continue
        if lo <= t < hi:
            grouped.setdefault(t, set()).add(v)
    return sorted((t, next(iter(v))) for t,v in grouped.items() if len(v)==1)


def summarize(d, key, start, end, collected):
    if end <= start:
        return {'status': 'UNAVAILABLE', 'n': 0}
    rows = series(d, key, start, min(end, collected)) if collected > start else []
    interval = INTERVALS[key]
    minutes = (end.timestamp()-start.timestamp())/60
    expected = math.ceil(minutes / interval)
    if key == 'steps':
        # Count only complete quarter-hour bins inside the window.
        expected = max(0, math.floor(end.timestamp()/900) - math.ceil(start.timestamp()/900))
    coverage = min(1, len(rows)/expected) if expected else None
    result = {'n': len(rows), 'expected_approx': expected,
              'coverage_pct': rounded(coverage*100) if coverage is not None else None,
              'status': 'OK' if coverage is not None and coverage >= MIN_COVERAGE and rows else 'INSUFFICIENT'}
    if not rows:
        return result
    values = [v for _,v in rows]
    result['first_at'] = datetime.fromtimestamp(rows[0][0]/1000, start.tzinfo).isoformat()
    result['last_at'] = datetime.fromtimestamp(rows[-1][0]/1000, start.tzinfo).isoformat()
    result['last_age_at_window_end_min'] = rounded((end.timestamp()-rows[-1][0]/1000)/60)
    if key == 'steps':
        result['observed_steps'] = sum(values)
    else:
        result.update(avg=rounded(mean(values)), minimum=min(values), maximum=max(values))
        if key == 'body_battery':
            result.update(first=values[0], last=values[-1], observed_change=values[-1]-values[0])
    return result


def usable_window(x, start, end, collected):
    """Project rule: completed window, enough samples and nearby endpoints."""
    if collected < end or x.get('status') != 'OK':
        return False
    try:
        first = datetime.fromisoformat(x['first_at'])
        last = datetime.fromisoformat(x['last_at'])
        return (0 <= (first-start).total_seconds() <= 15*60
                and 0 <= (end-last).total_seconds() <= 15*60)
    except (KeyError, ValueError, TypeError):
        return False


def independent_freshness(d, key, start, collected):
    """Recalculate from accepted series, rather than trusting a label alone."""
    q = (d.get('quality') or {}).get(key) or {}
    rows = series(d, key, start, collected+timedelta(milliseconds=1))
    # Exclude any sample beyond the actual acquisition timestamp.
    rows = [(t,v) for t,v in rows if t <= collected.timestamp()*1000]
    last = datetime.fromtimestamp(rows[-1][0]/1000, start.tzinfo) if rows else None
    age = (collected-last).total_seconds()/60 if last else None
    status = ('NO_DATA' if age is None else 'FRESH' if age <= 15
              else 'CAUTION' if age <= 30 else 'STALE')
    consistent = False
    if last and number(q.get('delay_minutes')):
        try:
            reported_last = datetime.fromisoformat(q['last_valid'])
            consistent = (reported_last == last and abs(q['delay_minutes']-age) <= 0.051
                          and q.get('freshness') == status
                          and q.get('valid_unique') == len(rows))
        except (KeyError, TypeError, ValueError):
            pass
    return {'status':status, 'age_at_collection_min':round(age,1) if age is not None else None,
            'last_valid':last.isoformat() if last else None,
            'metadata_consistent':consistent}

def getnum(obj, key, low=0, high=float('inf')):
    x = obj.get(key)
    return x if number(x) and low <= x <= high else None


def sleep_stage_check(s):
    """Keep exact source values and distinguish small discrepancies from invalid data."""
    total = getnum(s, 'sleepTimeSeconds', 1, 86400)
    stages = [getnum(s, k, 0, 86400) for k in
              ('deepSleepSeconds', 'lightSleepSeconds', 'remSleepSeconds')]
    result = {'status': 'UNAVAILABLE_OR_INVALID', 'reported_sleep_seconds': total,
              'stage_sum_seconds': None, 'difference_seconds': None,
              'absolute_difference_seconds': None,
              'tolerance_seconds': SLEEP_STAGE_TOLERANCE_SECONDS,
              'note': 'Software tolerance only; not a medical or Garmin standard. Source durations unchanged.'}
    if total is None or any(v is None for v in stages):
        return result
    stage_sum = sum(stages)
    delta = stage_sum - total
    result.update(stage_sum_seconds=stage_sum, difference_seconds=delta,
                  absolute_difference_seconds=abs(delta))
    if stage_sum <= 0 or stage_sum > 86400:
        result['status'] = 'UNAVAILABLE_OR_INVALID'
    elif delta == 0:
        result['status'] = 'EXACT'
    elif abs(delta) <= SLEEP_STAGE_TOLERANCE_SECONDS:
        result['status'] = 'WITHIN_TOLERANCE'
    else:
        result['status'] = 'MISMATCH'
    return result


def day_report(d, raw, stamp, start_trade, end_trade):
    day = date.fromisoformat(d['date'])
    tz, tz_label = day_zone(day, stamp)
    start = clock(day,'00:00',tz)
    cutoff = clock(day,'22:00',tz)
    tr1, tr2 = clock(day,start_trade,tz), clock(day,end_trade,tz)
    if not start+timedelta(minutes=30) <= tr1 < tr2 <= cutoff-timedelta(hours=1):
        raise ValueError('INVALID TRADING WINDOW')
    wake, wake_source = wake_time(raw,day,tz)
    periods = {'morning': (wake, wake+timedelta(hours=1)) if wake and wake+timedelta(hours=1)<=cutoff else None,
               'pre_trading': (tr1-timedelta(minutes=30),tr1), 'during_trading':(tr1,tr2),
               'post_trading':(tr2,tr2+timedelta(hours=1)), 'evening':(cutoff-timedelta(hours=1),cutoff)}
    windows = {}
    for name,pair in periods.items():
        if pair is None:
            windows[name] = {'status':'UNAVAILABLE','reason':wake_source}
            continue
        a,b = pair
        windows[name] = {'start':a.isoformat(),'end':b.isoformat(),
                         **{k:summarize(d,k,a,b,stamp) for k in INTERVALS}}
        for k in INTERVALS:
            windows[name][k]['eligible_for_comparison'] = usable_window(windows[name][k],a,b,stamp)
    s = d.get('sleep') or {}; h = d.get('hrv_summary') or {}; act = d.get('activity') or {}
    daily = {'sleep_minutes': rounded(s['sleepTimeSeconds']/60) if getnum(s,'sleepTimeSeconds',1,86400) is not None else None,
             'sleep_score':getnum(s,'sleepScore',0,100),'hrv_night_ms':getnum(h,'lastNightAvg',1),
             'resting_heart_rate':getnum(act,'restingHeartRate',1,300)}
    stress = summarize(d,'stress',start,cutoff,stamp)
    battery = summarize(d,'body_battery',start,cutoff,stamp)
    hr_day = summarize(d,'heart_rate',start,cutoff,stamp)
    day_quality = {'stress':stress,'body_battery':battery,'heart_rate':hr_day}
    for k,x in day_quality.items():
        x['eligible_for_comparison'] = usable_window(x,start,cutoff,stamp)
    daily['stress_avg_to_22'] = stress.get('avg') if stress['eligible_for_comparison'] else None
    daily['body_battery_near_22'] = battery.get('last') if battery['eligible_for_comparison'] else None
    freshness = {k:independent_freshness(d,k,start,stamp) for k in ('stress','heart_rate','body_battery')}
    holds, core_cautions, window_cautions = [], [], []
    if stamp < cutoff:
        holds.append('collection before 22:00 cutoff')
    for k,x in freshness.items():
        if x['status'] != 'NO_DATA' and not x['metadata_consistent']:
            holds.append(k+': freshness metadata inconsistent')
        elif x['status'] in ('NO_DATA','STALE'):
            core_cautions.append(k+': '+x['status'])
        elif x['status'] == 'CAUTION':
            core_cautions.append(k+': sample age above 15 minutes')
    for k,x in day_quality.items():
        if not x.get('n'):
            core_cautions.append(k+': no daily samples')
        elif not x['eligible_for_comparison']:
            core_cautions.append(k+': daily coverage or endpoints insufficient')
    # Daily overnight summaries remain distinct from individual HRV samples.
    hrv_samples = []
    for row in (d.get('series') or {}).get('hrv',[]) or []:
        if isinstance(row,list) and len(row)>=2 and number(row[0]) and number(row[1]) and row[1]>0 and row[0]<=stamp.timestamp()*1000:
            hrv_samples.append((row[0],row[1]))
    grouped = {}
    for t,val in hrv_samples:
        grouped.setdefault(t,set()).add(val)
    hrv_values = [next(iter(vals)) for vals in grouped.values() if len(vals)==1]
    hrv_details = {'garmin_night_avg_ms':daily['hrv_night_ms'],
                   'accepted_sample_n':len(hrv_values),
                   'simple_sample_mean_ms':rounded(mean(hrv_values)) if hrv_values else None,
                   'note':'Garmin summary and simple sample mean are distinct; exact Garmin aggregation is unverified.'}
    for k in ('sleep_minutes','sleep_score','hrv_night_ms','resting_heart_rate'):
        if daily[k] is None:
            core_cautions.append(k+': unavailable')
    sleep_check = sleep_stage_check(s)
    warnings = []
    if sleep_check['status'] == 'WITHIN_TOLERANCE':
        warnings.append('sleep stage sum differs by '+str(sleep_check['absolute_difference_seconds'])+' seconds; within project tolerance')
    elif sleep_check['status'] == 'MISMATCH':
        core_cautions.append('sleep stage sum mismatch exceeds tolerance')
    elif sleep_check['status'] == 'UNAVAILABLE_OR_INVALID':
        core_cautions.append('sleep stage durations unavailable or invalid')
    if sleep_check['status'] in ('EXACT', 'WITHIN_TOLERANCE', 'MISMATCH'):
        flag = s.get('stage_sum_matches')
        if type(flag) is not bool or flag != (sleep_check['status'] == 'EXACT'):
            holds.append('sleep stage sum metadata inconsistent')
    for name,w in windows.items():
        for k in ('stress','heart_rate','body_battery'):
            if not w.get(k,{}).get('eligible_for_comparison'):
                window_cautions.append(name+'.'+k+': incomplete or insufficient')
    # Keep the original metric thresholds, even for LIMITED delivery.
    if sleep_check['status'] not in ('EXACT','WITHIN_TOLERANCE'):
        daily['sleep_minutes'] = None
    usable = any(number(v) for v in daily.values()) or any(
        item.get('eligible_for_comparison') is True
        for group in [day_quality, *windows.values()]
        for key in ('stress','heart_rate','body_battery')
        for item in [group.get(key,{})])
    if not usable:
        holds.append('no usable overnight, daily or window metric')
    gate = 'HOLD' if holds else 'CAUTION' if core_cautions or window_cautions else 'READY'
    delivery = {'allowed': not holds,
                'mode': 'BLOCKED' if holds else 'LIMITED' if gate == 'CAUTION' else 'FULL',
                'blocking_reasons': holds,
                'window_limitations': window_cautions}
    if core_cautions:
        delivery['metric_limitations'] = core_cautions
    return {'date':d['date'],'collected_at':d['collected_at'],'timezone':tz_label,'source':d['source'],
            'analysis_gate':gate,'gate_reasons':holds+core_cautions+window_cautions,
            'report_delivery':delivery,'warnings':warnings,'freshness':freshness,'daily':daily,'sleep':s,'sleep_stage_check':sleep_check,'hrv_summary':h,
            'hrv_sample_check':hrv_details,'wake_source':wake_source,
            'activity_at_collection':act,'windows':windows,'day_to_22_quality':day_quality}


def metrics(report):
    out = dict(report['daily'])
    for key,metric in [('stress','stress_avg_to_22'),('body_battery','body_battery_near_22')]:
        if not report['freshness'][key]['metadata_consistent']:
            out[metric] = None
    for name,window in report['windows'].items():
        for k in ('stress','heart_rate','body_battery'):
            x=window.get(k,{})
            out[name+'.'+k+'.avg'] = x.get('avg') if x.get('eligible_for_comparison') and report['freshness'][k]['metadata_consistent'] else None
    return out


def export_report(filename):
    """Return sanitized, trustworthy report input for the exact saved Analysis file."""
    m = ANALYSIS_PATTERN.fullmatch(filename)
    if not m:
        raise ValueError('INVALID ANALYSIS FILE NAME')
    path = ARCHIVE / filename
    report = json.loads(path.read_text(encoding='utf-8'))
    processed_name = 'Processed_' + filename[len('Analysis_'):]
    if (report.get('schema_version') != 1 or report.get('analyst_version') not in ('1.3', VERSION)
            or report.get('processed_file') != processed_name):
        raise ValueError('ANALYSIS VERSION OR SOURCE MISMATCH')
    d, raw, stamp = load(ARCHIVE / processed_name)
    hours = report['settings']['trade_window_planned_not_verified']
    if not isinstance(hours, list) or len(hours) != 2:
        raise ValueError('INVALID ANALYSIS SETTINGS')
    expected = day_report(d, raw, stamp, *hours)
    if report.get('today') != expected:
        raise ValueError('ANALYSIS DATA OR DELIVERY DECISION MISMATCH')
    delivery = expected['report_delivery']
    if delivery['allowed'] is not True:
        raise ValueError('REPORT DELIVERY BLOCKED')
    if (expected['analysis_gate'], delivery['mode']) not in (
            ('READY', 'FULL'), ('CAUTION', 'LIMITED')):
        raise ValueError('INVALID REPORT MODE')
    # Keep the original local Analysis file unchanged. Only the exported payload
    # removes descriptive aggregates from windows that fail the quality rules.
    output = copy.deepcopy(report)
    public = output['today']
    if public['sleep_stage_check']['status'] not in ('EXACT','WITHIN_TOLERANCE'):
        public['sleep'] = {'sleepScore':public['daily']['sleep_score']}
        public['sleep_stage_check'] = {'status':'EXCLUDED'}
    if public['daily']['sleep_score'] is None:
        public['sleep'].pop('sleepScore',None)
    if public['daily']['hrv_night_ms'] is None:
        public['hrv_summary'] = {}
        public['hrv_sample_check'] = {'status':'EXCLUDED'}
    if public['daily']['resting_heart_rate'] is None:
        public['activity_at_collection'].pop('restingHeartRate',None)
    for k,v in metrics(expected).items():
        if v is None:
            output['comparisons'].pop(k,None)
    for window in [public['day_to_22_quality'], *public['windows'].values()]:
        for key in INTERVALS:
            x = window.get(key)
            if not isinstance(x, dict) or x.get('eligible_for_comparison') is True:
                continue
            for field in ('avg','minimum','maximum','first','last','observed_change','observed_steps'):
                x.pop(field, None)
            x['excluded_from_interpretation'] = True
    output['report_input_rules'] = [
        'LIMITED: state missing metrics and last valid times. Use only eligible periods. Never extrapolate missing evening data, infer current recovery from older measurements or reconstruct excluded daily means from chart points. Activity totals are recorded values only.',
        'A window marked ineligible or excluded must be described as insufficient; never infer or impute its values.',
        'Compare only if the current metric and historical mean are valid. Report valid_days. A null change_pct is unavailable, not zero.',
        'Insufficient stress coverage may be selective rather than random; valid-sample means are not proof of total-period stress.',
        'Planned trading windows do not prove actual trading. No mental or trading behavior claim without corresponding records.',
        'Data quality permission is not medical or trading readiness; do not treat it as permission to trade.'
    ]
    payload = json.dumps(output, ensure_ascii=False, allow_nan=False)
    print('P02_JSON_OK')
    print(payload)


def main():
    p=argparse.ArgumentParser(); p.add_argument('filename'); p.add_argument('--trade-start',default='16:00'); p.add_argument('--trade-end',default='18:00')
    p.add_argument('--dry-run',action='store_true',help='Never write any archive files')
    p.add_argument('--export-report',action='store_true',help='Validate and export an existing Analysis JSON; do not write files')
    args=p.parse_args()
    if args.export_report:
        if args.dry_run:
            raise ValueError('CHOOSE ONE MODE')
        export_report(args.filename)
        return
    if not PATTERN.fullmatch(args.filename):
        raise ValueError('INVALID PROCESSED FILE NAME')
    path=ARCHIVE/args.filename
    d,raw,stamp=load(path)
    today=day_report(d,raw,stamp,args.trade_start,args.trade_end)
    day=date.fromisoformat(today['date']); current=metrics(today); histories={}; skipped=[]
    # A single value per metric per calendar day; newest usable snapshot wins.
    for f in sorted(ARCHIVE.glob('Processed_*_Evening_*.json'),reverse=True):
        m=PATTERN.fullmatch(f.name)
        if not m: continue
        try:
            prior=date.fromisoformat(m.group(1))
            if not 1 <= (day-prior).days <= 30: continue
            x,r,t=load(f); values=metrics(day_report(x,r,t,args.trade_start,args.trade_end))
            if not any(number(val) for val in values.values()): continue
            dest=histories.setdefault(prior,{})
            for k,v in values.items():
                if number(v) and k not in dest: dest[k]=v
        except (ValueError,KeyError,TypeError,OSError) as exc:
            skipped.append({'file':f.name,'reason':str(exc)[:160]})
    comparisons={}
    for k,v in current.items():
        comparisons[k]={}
        for n in (7,14,30):
            vals=[x[k] for dt,x in histories.items() if (day-dt).days<=n and k in x]
            avg=mean(vals) if vals else None
            comparisons[k][str(n)]={'valid_days':len(vals),'mean':rounded(avg),
                'change_pct':rounded((v-avg)/avg*100) if number(v) and avg not in (0,None) else None}
    report={'schema_version':1,'analyst_version':VERSION,'processed_file':path.name,'today':today,'comparisons':comparisons,
            'historical_days_available':len(histories),'skipped_historical_files':skipped,
            'settings':{'cutoff_local':'22:00','trade_window_planned_not_verified':[args.trade_start,args.trade_end],
                        'minimum_approx_coverage_pct':70,'endpoint_tolerance_min':15,
                        'sleep_stage_tolerance_seconds':SLEEP_STAGE_TOLERANCE_SECONDS},
            'limitations':['Five windows use planned hours, not verified execution times. No conclusions about trading on non-trading days.',
                'Coverage threshold is a project rule, not clinical. Missing values are not imputed. Partial-window values are observed only.',
                'Freshness is sample age at collection, not actual device sync time. Report delivery is separately authorized: READY permits FULL, CAUTION permits LIMITED for usable metrics only, and HOLD always blocks delivery.',
                'Incomplete stress samples can be selective; even eligible means describe valid samples, not all moments in a window.',
                'HRV and sleep are overnight measures. Mental and actual trading information have not been supplied.',
                'Comparisons require complete windows, sufficient approximate coverage, endpoints within 15 minutes and consistent sample metadata; overnight summaries are evaluated separately.',
                'Sleep stages are estimates; small stage-total discrepancies are retained and flagged, not corrected.',
                'All thresholds are project rules, not clinical or trading readiness thresholds.']}
    out=path.with_name('Analysis_'+path.name[len('Processed_'):]); tmp=out.with_suffix('.tmp')
    payload=json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)
    if args.dry_run:
        print('DRY RUN: NO FILE WRITTEN')
    else:
        tmp.write_text(payload,encoding='utf-8'); tmp.replace(out)
        print('ANALYSIS FILE SAVED: True')
    print('ANALYST VERSION:',VERSION); print('ANALYSIS GATE:',today['analysis_gate'])
    print('REPORT DELIVERY:', 'ALLOWED' if today['report_delivery']['allowed'] else 'BLOCKED')
    print('REPORT MODE:',today['report_delivery']['mode'])
    print('HISTORY DAYS:',len(histories)); print('FILE:',out.name)
    print('WAKE SOURCE:',today['wake_source']); print('HRV SAMPLE CHECK:',today['hrv_sample_check'])
    print('GATE REASONS:',today['gate_reasons'])
    print('SLEEP STAGE CHECK:',today['sleep_stage_check']['status'])
    print('SLEEP STAGE DIFFERENCE SECONDS:',today['sleep_stage_check']['difference_seconds'])
    print('WARNINGS:',today['warnings'])
    for k,v in today['windows'].items():
        print(k.upper(), 'STRESS:',v.get('stress',{}).get('n',0),'HR:',v.get('heart_rate',{}).get('n',0),'BB:',v.get('body_battery',{}).get('n',0))

if __name__=='__main__':
    main()
