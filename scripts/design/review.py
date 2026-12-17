"""Build a standalone screenshot viewer or a relative-path viewer inside the QA bundle."""
import argparse
import base64
import json
from pathlib import Path

FEATURED = [
    "dashboard", "prices", "watch", "system", "scorecard", "app-onboarding",
    "app-restaurant", "app-subscription", "login", "home", "resources", "staff",
]
HTML = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Appertivo design review</title>
<style>
body{margin:0;color:#111416;background:#edf2f2;font:16px system-ui}
header,main{display:flex;gap:16px;justify-content:center;padding:16px}
header{background:#151b1d;color:white;align-items:center;flex-wrap:wrap}
select,button{font:inherit;min-height:44px;border:0;border-radius:8px;padding:8px;max-width:100%}
figure{margin:0;min-width:0;text-align:center}figcaption{margin-bottom:12px;font-weight:600}
img{max-width:100%;box-shadow:0 2px 12px #11141618}
@media(max-width:760px){main{flex-direction:column-reverse}header{gap:8px}strong{width:100%;text-align:center}}
</style>
<header><strong>Appertivo · Design review</strong>
<select id="screenName" aria-label="Screen"></select>
<select id="widthChoice" aria-label="Viewport width"></select>
<button id="previous">Previous</button><button id="next">Next</button></header>
<main></main>
<script>
const images=IMAGES;
const select=document.querySelector('#screenName'), widths=document.querySelector('#widthChoice');
const names=Object.keys(images);
for(const name of names) select.add(new Option(name.replaceAll('-',' '),name));
function show(){
 const main=document.querySelector('main');
 main.replaceChildren();
 for(const [label,src] of Object.entries(images[select.value][widths.value])){
  const figure=document.createElement('figure'), caption=document.createElement('figcaption'), img=new Image();
  caption.textContent=label+' · '+widths.value+' px';
  img.src=src;
  img.alt=select.value+' '+caption.textContent;
  figure.append(caption,img);
  main.append(figure);
 }
}
function change(){
 const current=widths.value||'390';
 widths.replaceChildren();
 for(const w of Object.keys(images[select.value])) widths.add(new Option(w+' px',w,false,w===current));
 show();
}
select.onchange=change;
widths.onchange=show;
for(const [id,delta] of [['previous',-1],['next',1]]){
 document.getElementById(id).onclick=()=>{
  select.selectedIndex=(select.selectedIndex+delta+names.length)%names.length;
  change();
 };
}
change();
</script></html>"""


def build(folder, target, compact):
    images = {}
    for name in FEATURED + sorted(set(json.loads((folder / "results.json").read_text())) - set(FEATURED)):
        if compact and name not in FEATURED:
            continue
        images[name] = {}
        for width in ([390, 1280] if compact else [375, 390, 768, 1280, 1440]):
            filename = f"{name}-{width}.jpg"
            pair = images[name][width] = {}
            for label, path in [("Before", Path("docs/design/screenshots/before") / filename),
                                ("After", folder / filename)]:
                if label == "Before" and not path.exists():
                    continue
                if not path.is_file():
                    raise FileNotFoundError(path)
                if compact:
                    pair[label] = "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()
                else:
                    pair[label] = f"screenshots/{'final' if label == 'After' else 'before'}/{filename}"
    target.write_text(HTML.replace("IMAGES", json.dumps(images)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--compact", action="store_true")
    args = parser.parse_args()
    build(args.folder, args.target, args.compact)
