"""Bounded numeric-neighbor search for small, already valid inputs."""
import re

def neighbors(text, accept, limit=24):
    if len(text)>4096:
        return []
    found=[]
    seen={text}
    fields=list(re.finditer(r"(?<!\S)[+-]?\d{1,10}(?!\S)",text))
    values=list(dict.fromkeys(int(f.group()) for f in fields))
    for mode in ("minus","plus","existing","boundary"):
        for field in fields:
            v=int(field.group())
            options={"minus":[v-1],"plus":[v+1],"existing":values[:12],
                     "boundary":[0,1,2,10,100,1000,1000000000]}[mode]
            for x in options:
                candidate=text[:field.start()]+str(x)+text[field.end():]
                if candidate in seen:
                    continue
                seen.add(candidate)
                if accept(candidate):
                    found.append(candidate)
                    if len(found)>=limit:
                        return found
    return found
