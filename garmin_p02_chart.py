"""Garmin P02 15-minute chart exporter. Install beside garmin_p02_analyst_v1_3.py.
Use in place of v1.3 only in the export shortcut. Standard library only.
"""
import contextlib, io, json, os, runpy, sys, tempfile
from pathlib import Path
from datetime import datetime, timedelta
from statistics import mean

def timeline(engine, processed, stamp, today):
    tz = engine['day_zone'](stamp.date(), stamp)[0]
    midnight = stamp.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = []
    for i in range(88):
        start = midnight + timedelta(minutes=i*15)
        end = start + timedelta(minutes=15)
        row = [start.strftime('%H:%M')]
        for key in ('stress','body_battery'):
            samples = engine['series'](processed,key,start,end)
            parent_ok = all(w.get(key,{}).get('eligible_for_comparison') is True
                            for w in today['windows'].values()
                            if 'start' in w and datetime.fromisoformat(w['start']) < end
                            and datetime.fromisoformat(w['end']) > start)
            valid = parent_ok and stamp >= end and len(samples) >= 4
            row.append(round(mean(v for _,v in samples),1) if valid else None)
        rows.append(row)
    trade = today['windows']['during_trading']
    return dict(columns=['start_local','stress','body_battery'], minutes=15,
                planned=[trade[k][11:16] for k in ('start','end')],
                rules='Means over [start,start+15min), minimum 4 of 5 valid samples per metric. Exclude overlapping ineligible windows. Null = gap. Plot only, do not recalculate daily metrics.',
                rows=rows)

def draw(chart, day):
    rows = chart['rows']
    blue,orange,ink,muted = '#006fa6','#cb5518','#122c40','#516679'
    x = lambda minutes: 76 + minutes*1.0
    y = lambda n: 588-4*n
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="704" viewBox="0 0 1440 704">',
             '<rect width="1440" height="704" fill="#ffffff"/>',
             '<g font-family="Arial, DejaVu Sans, sans-serif">']
    def label(a,b,s,size=21,color=muted,anchor='start',weight=400):
        parts.append(f'<text x="{a}" y="{b}" font-size="{size}" fill="{color}" text-anchor="{anchor}" font-weight="{weight}">{s}</text>')
    label(76,58,'Stress &amp; Body Battery',37,ink,weight=700)
    label(1396,56,day+'  ·  Berlin',25,ink,'end')
    for j,c,pos,name in [(1,orange,76,'Stress'),(2,blue,365,'Body Battery')]:
        count=sum(r[j] is not None for r in rows)
        parts.append(f'<circle cx="{pos+8}" cy="104" r="8" fill="{c}"/>')
        label(pos+27,112,f'{name}   {count}/88',23,c,weight=600)
    t0,t1=chart['planned']
    def minute(t):return int(t[:2])*60+int(t[3:])
    a,b=x(minute(t0)),x(minute(t1))
    parts.append(f'<rect x="{a}" y="188" width="{b-a}" height="400" fill="#ece9fa"/>')
    label(max(230,min(1190,(a+b)/2)),165,f'Planned session  {t0}–{t1}',20,'#63588f','middle')
    for n in range(0,101,20):
        parts.append(f'<path d="M76 {y(n)} H1396" stroke="#d8e1e9" stroke-width="1.5"/>')
        label(60,y(n)+7,n,20,muted,'end')
    for h in range(0,23,2):
        u=x(60*h)
        parts.append(f'<path d="M{u} 188 V588" stroke="#e2e8ef" stroke-dasharray="4 6"/>')
        label(u,624,f'{h:02d}:00',21,muted,'middle')
    for j,c in [(2,blue),(1,orange)]:
        last=None
        for i,row in enumerate(rows):
            v=row[j]
            if v is None:
                last=None
                continue
            u,w=x(i*15+7.5),round(y(v),2)
            if last:
                parts.append(f'<path d="M{last[0]} {last[1]} L{u} {w}" stroke="{c}" stroke-width="3.6" stroke-linecap="round"/>')
            parts.append(f'<circle cx="{u}" cy="{w}" r="4" fill="{c}"><title>{row[0]} · {v}</title></circle>')
            last=u,w
    label(76,674,'15-minute means  ·  Points at interval centers  ·  Gaps indicate insufficient or excluded data',21)
    return ''.join(parts+['</g></svg>'])

def main():
    args = [v for v in sys.argv[1:] if v!='--export-report']
    if len(args)!=1: raise ValueError('Expected one Analysis filename')
    folder=Path.home()/'Documents'
    engine=runpy.run_path(str(folder/'garmin_p02_analyst_v1_3.py'))
    buf=io.StringIO()
    with contextlib.redirect_stdout(buf):
        engine['export_report'](args[0])
    key,payload=buf.getvalue().split('\n',1)
    if key!='P02_JSON_OK': raise ValueError('Export rejected')
    report=json.loads(payload)
    today=report['today']
    archive=engine['ARCHIVE']
    data,raw,stamp=engine['load'](archive/report['processed_file'])
    if engine['day_report'](data,raw,stamp,*report['settings']['trade_window_planned_not_verified'])!=json.loads((archive/args[0]).read_text(encoding='utf-8'))['today']:
        raise ValueError('Inputs changed during export')
    chart=timeline(engine,data,stamp,today)
    report['chart_15m']=chart
    path=archive/('Chart_'+args[0][9:-5]+'.svg')
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=archive,delete=False) as out:
            tmp=Path(out.name)
            out.write(draw(chart,today['date']))
        os.replace(tmp,path)
        chart['saved_file']=path.name
    except OSError:
        chart['saved_file']=None
        chart['warning']='Could not save chart. Text report still available.'
    finally:
        if tmp is not None and tmp.exists():
            try: tmp.unlink()
            except OSError: pass
    output=json.dumps(report,ensure_ascii=False,allow_nan=False,separators=(',',':'))
    print(key)
    print(output)

if __name__=='__main__':
    main()
