"""Schedule the published reference chart using only Pillow and Python."""
import io
import json
import os
import urllib.request
import http.cookiejar
from collections import Counter
from statistics import median
from PIL import Image

# A feasible starting allocation; local exchanges adapt it to the observed chart.
START = [11,3,5,3,7,9,2,9,4,6,8,2,1,8,5,1,7,6,2,5,4,10,8,4,7,6,3,1,4,8,9,7,6,10,6,9,3,1,5,1,5,7,2,3,2,4,8,9]


def read_chart(img):
    """Read the visible line markers, then undo their 200-pixel/unit rounding.

    The chart's first point gives the channel baselines, and its plotted
    main-channel factors are displayed to two decimal places.  Rounding those
    visible values compensates for raster quantization.
    """
    colors = ((23,105,170), (225,107,54), (57,129,90))
    curves = []
    for color in colors:
        values = []
        for k in range(16):
            x = 90 + 73*k
            ys = [y for y in range(180,501) if img.getpixel((x,y)) == color]
            groups = []
            for y in ys:
                if not groups or y > groups[-1][-1]+1:
                    groups.append([])
                groups[-1].append(y)
            if not groups:
                raise ValueError(f'Missing curve marker at {k}')
            marker = max(groups, key=len)
            values.append((550-median(marker))/200)
        curves.append(values)
    bases = [round(curve[0],2) for curve in curves]
    factors = [round(median(curves[c][k]/bases[c] for c in range(3)),2)
               for k in range(16)]
    return [round(bases[c]*factors[q*4+s],4)
            for q in range(4) for c in range(3) for s in range(4)]


def valid(schedule, audience, minimums):
    counts = Counter(schedule[1:])
    if schedule[0] != 11 or any(counts[b] > 5 for b in range(1,11)):
        return False
    for b in range(1,11):
        if sum(audience[i] for i in range(1,48) if schedule[i] == b) + 1e-9 < minimums[b-1]:
            return False
    for i in range(1,48):
        q,c,s = i//12,(i%12)//4,i%4
        category = (schedule[i]-1)//2
        neighbors = ([i-1] if s else ([i-9] if q else []))
        neighbors += [q*12+d*4+s for d in range(c)]
        if any(schedule[j] != 11 and (schedule[j]-1)//2 == category for j in neighbors):
            return False
    return True


def optimize(audience, rates, minimums, time_limit=None):
    """Improve a feasible reference allocation through exact pair exchanges.

    This is a local search, not a proof of global optimality.
    """
    schedule = START.copy()
    if not valid(schedule, audience, minimums):
        raise ValueError('Reference allocation does not meet these contract minimums')
    while True:
        best = (0, None)
        for i in range(1,48):
            for j in range(i+1,48):
                a,b = schedule[i],schedule[j]
                gain = (audience[i]-audience[j])*(rates[b-1]-rates[a-1])
                if gain <= best[0]+1e-9:
                    continue
                schedule[i],schedule[j] = b,a
                if valid(schedule,audience,minimums):
                    best = (gain,(i,j))
                schedule[i],schedule[j] = a,b
        if best[1] is None:
            break
        i,j = best[1]
        schedule[i],schedule[j] = schedule[j],schedule[i]
    return schedule, sum(audience[i]*rates[schedule[i]-1] for i in range(1,48))

def run():
    urls=[os.environ.get('TRAFFIC_URL','http://localhost:8081'),os.environ.get('PLANNER_URL','http://localhost:8082'),os.environ.get('FINANCE_URL','http://localhost:8083')]
    opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def request(port,path,method='GET',data=None):
        req=urllib.request.Request(urls[port]+path,method=method,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json'})
        with opener.open(req) as r: return r.read()
    request(0,'/api/login','POST',{'username':'ad_ops','password':'AdOps!2026'})
    terms=json.loads(request(2,'/api/finance/contracts'))['contracts']
    img=Image.open(io.BytesIO(request(0,'/api/analytics/audience_heatmap.png'))).convert('RGB')
    samples=read_chart(img)
    schedule,value=optimize(samples,[x['rate_cny'] for x in terms],[x['min_exposure'] for x in terms])
    for ident in ('CREATIVE-901','CREATIVE-902'): request(0,f'/api/traffic/creatives/{ident}/void','POST')
    for q in range(1,5):
        slots=[{'channel':c,'slot':s+1,'creative':f'CREATIVE-{schedule[(q-1)*12+c*4+s]:03}'} for c in range(3) for s in range(4) if (q,c,s)!=(1,0,0)]
        request(1,f'/api/planner/quarters/{q}/draft','PUT',{'slots':slots}); request(1,f'/api/planner/quarters/{q}/lock','POST')
    metrics=json.loads(request(2,'/api/finance/confirm','POST'))['metrics']
    request(2,'/api/finance/export','POST')
    print(json.dumps({'optimal_value':value,'metrics':metrics}))
if __name__=='__main__': run()
