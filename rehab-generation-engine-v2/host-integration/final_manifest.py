"""Final assembled file identity; independent of the base host manifest."""
import hashlib,json
from pathlib import Path
NAME='ASSEMBLED_FILES.json'
def files(root):
    return {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob('*')) if p.is_file() and p != root/NAME}
def write(root):
    root=Path(root)
    payload={'schema':'uzcure-assembled-files/1','inputs':(root/'ASSEMBLY.txt').read_text(encoding='utf-8'),'files':files(root)}
    (root/NAME).write_text(json.dumps(payload,sort_keys=True,indent=2)+'\n',encoding='utf-8')
    return payload
def verify(root):
    root=Path(root);manifest=json.loads((root/NAME).read_text(encoding='utf-8'))
    if manifest['files']!=files(root):raise ValueError('Assembled file identity mismatch')
    return len(manifest['files'])
if __name__=='__main__':
    import sys
    write(sys.argv[1]);print('Final assembled files verified:',verify(sys.argv[1]))
