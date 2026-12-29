"""Combine a P02 analysis and its saved Persian text report, offline."""
from pathlib import Path
import contextlib, io, json, os, re, runpy, sys, tempfile
from html import escape

HEAD="""<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>Garmin P02 | DATE</title>
<style>
*{box-sizing:border-box}body{background:#eef3f6;color:#173248;margin:0;font:16px/1.95 Tahoma,Arial,sans-serif}
main{max-width:900px;margin:auto;padding:14px}header,section{border-radius:18px;padding:20px;margin:12px 0;background:white}
header{background:#102f45;color:white}header div{display:flex;justify-content:space-between;color:#92e2da;font:bold 14px Arial;letter-spacing:1px}
h1{font-size:26px;margin:14px 0 0}h2{font-size:19px;margin:12px 0 6px;color:#0b6869}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:8px;margin:12px 0}.metrics div{background:#eff6f7;padding:10px;border-radius:10px;font-size:14px}.metrics b{display:block;color:#0b6869;font-size:21px}p{margin:6px 0}.scroll{overflow:auto}svg{display:block;width:100%;height:auto;min-width:660px;direction:ltr}
output{display:block;background:#eff6f7;text-align:center;padding:6px;border-radius:8px;font-size:14px}
small,summary{color:#496175}summary{cursor:pointer}table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
td,th{text-align:center;padding:9px 6px;border-bottom:1px solid #e1eaef}th{background:#e8f4f3;color:#0e5558}
tr:nth-child(even){background:#f6f9fb}tr{break-inside:avoid}details{margin-top:12px}
@media(max-width:540px){main{padding:0 8px}section,header{padding:13px}td,th{font-size:13px;padding:7px 3px}}
@media print{body{background:white}svg{min-width:0}section{padding:0}header,header div{color:#173248}details{display:none}.scroll{overflow:visible}}
</style><main>"""
JS="""<script>
const s=document.querySelector('svg'),o=document.querySelector('output'),rows=document.querySelectorAll('details tbody tr');
function show(e){
 let i=Math.floor(((e.clientX-s.getBoundingClientRect().left)*1440/s.getBoundingClientRect().width-76)/15);
 if(i<0||i>=rows.length)return;
 let v=rows[i].cells;
 o.textContent=v[0].textContent+'  |  استرس '+v[1].textContent+'  |  انرژی '+v[2].textContent;
}
s.addEventListener('pointermove',show);s.addEventListener('click',show);
</script>"""

def table(rows):
    def row(values,tag):
        return '<tr>'+''.join(f'<{tag}><bdi>{escape(str(v)) if v is not None else "—"}</bdi></{tag}>' for v in values)+'</tr>'
    return '<div class="scroll"><table><thead>'+row(rows[0],'th')+'</thead><tbody>'+''.join(row(r,'td') for r in rows[1:])+'</tbody></table></div>'

def format_text(text):
    lines=text.splitlines()
    result=[]
    i=0
    while i<len(lines):
        line=lines[i].strip()
        cards=[]
        while i+2<len(lines) and lines[i].strip() and not lines[i+1].strip() and lines[i+2].startswith('# '):
            cards.append('<div>'+escape(lines[i])+'<b><bdi dir="ltr">'+escape(lines[i+2][2:])+'</bdi></b></div>')
            i+=3
            while i<len(lines) and not lines[i].strip():i+=1
        if cards:
            result.append('<div class="metrics">'+''.join(cards)+'</div>')
            continue
        if 'نمودار استرس و انرژی' in line and [x.strip() for x in lines[i+1:] if x.strip()][:3]==['Stress','Body Battery','Planned Trading']:
            i=next(j for j in range(i+1,len(lines)) if lines[j].strip()=='Planned Trading')+1
            continue
        if line.startswith('|'):
            rows=[]
            while i<len(lines) and lines[i].strip().startswith('|'):
                cells=[x.strip() for x in lines[i].strip().strip('|').split('|')]
                if not all(re.fullmatch('[-: ]+',x) for x in cells):rows.append(cells)
                i+=1
            if rows:result.append(table(rows))
            continue
        i+=1
        if not line:continue
        tag='h2' if line.startswith('#') else 'p'
        body=re.sub(r'\*\*(.+?)\*\*',r'<strong>\1</strong>',escape(line.lstrip('# ')))
        result.append(f'<{tag}>{body}</{tag}>')
    return ''.join(result)

def build(name):
    if not re.fullmatch(r'Analysis_[0-9]{4}-[0-9]{2}-[0-9]{2}_Evening_[0-9]{6}\.json',name):
        raise ValueError('Expected Analysis filename')
    folder=Path(__file__).resolve().parent
    analyst=runpy.run_path(str(folder/'garmin_p02_analyst_v1_3.py'))
    chart=runpy.run_path(str(folder/'garmin_p02_chart.py'))
    archive=analyst['ARCHIVE']
    out=io.StringIO()
    with contextlib.redirect_stdout(out):analyst['export_report'](name)
    key,body=out.getvalue().split('\n',1)
    report=json.loads(body)
    t=report['today']
    if key!='P02_JSON_OK' or t['report_delivery']['allowed'] is not True:raise ValueError('Blocked')
    src=archive/('Report_'+name[9:-5]+'.txt')
    text=src.read_text(encoding='utf-8-sig').strip()
    if not text:raise ValueError('Empty report')
    data,_,stamp=analyst['load'](archive/report['processed_file'])
    series=chart['timeline'](analyst,data,stamp,t)
    svg=chart['draw'](series,t['date'])
    mode='محدود' if t['report_delivery']['mode']=='LIMITED' else 'کامل'
    a,b=series['planned']
    page=HEAD.replace('DATE',escape(t['date']))+f"""
<header><div dir="ltr"><span>GARMIN / P02</span><span>{t['date']}</span></div>
<h1>گزارش شبانه</h1>گزارش {mode} · گردآوری در ساعت {t['collected_at'][11:19]} به وقت برلین</header>
<section><h2>استرس و ذخیرهٔ انرژی بدن</h2>
<b style="color:#cb5518">استرس</b> و <b style="color:#006fa6">انرژی بدن</b> از نیمه‌شب تا ساعت ۲۲
<div class="scroll" dir="ltr">{svg}</div>
<output>برای دیدن مقادیر، روی نمودار بزنید یا جدول را باز کنید.</output>
<small>هر نقطه میانگین ۱۵ دقیقه است. فاصله‌های خالی دادهٔ کافی یا مجاز ندارند. نوار بنفش بازهٔ برنامه‌ریزی‌شدهٔ <bdi>{escape(a)}–{escape(b)}</bdi> را نشان می‌دهد. هم‌زمانی تغییرات، رابطهٔ علّی را ثابت نمی‌کند.</small>
<details><summary>جدول مقادیر ۱۵ دقیقه‌ای</summary>"""
    page+=table([['شروع بازه','استرس','انرژی بدن']]+series['rows'])
    page+='</details></section><section>'+format_text(text)+'</section></main>'+JS+'</html>'
    dest=src.with_suffix('.html')
    tmp=None
    try:
        with tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=archive,delete=False) as f:
            tmp=Path(f.name)
            f.write(page)
        os.replace(tmp,dest)
    finally:
        if tmp and tmp.exists():tmp.unlink()
    return dest

if __name__=='__main__':
    if len(sys.argv)!=2:raise SystemExit('Expected one Analysis filename')
    print('FILE:',build(sys.argv[1]).name)
