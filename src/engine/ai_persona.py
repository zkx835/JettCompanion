"""Prompt configuration is separate from providers; no long-term memory or tools."""
import json
from pathlib import Path

def persona_prompt(mode='jett',strength=2,path=None):
    path=path or Path(__file__).with_name('jett_persona.json')
    data=json.loads(Path(path).read_text(encoding='utf-8'))
    base=data['boundaries']
    if mode=='assistant' or strength==0:return base+'\n'+data['assistant']
    return base+'\n'+data['jett']+'\n'+data['strength'][str(max(1,min(3,int(strength))))]
