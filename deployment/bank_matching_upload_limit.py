"""Install a route-specific Nginx upload limit; run from the deployed GitHub checkout as root.
The caller must back up /etc/nginx/conf.d/freshthreads.conf first.
"""
from pathlib import Path
import subprocess

path = Path('/etc/nginx/conf.d/freshthreads.conf')
marker = '# FreshThreads bank matching upload'
original = path.read_text()
if marker not in original:
    anchor = '    listen 443 ssl;'
    if original.count(anchor) != 1:
        raise SystemExit('Expected exactly one HTTPS server; inspect Nginx configuration before changing it.')
    block = '''    # FreshThreads bank matching upload
    location = /api/bank-reconciliation/analyze {
        client_max_body_size 6m;
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
'''
    path.write_text(original.replace(anchor, anchor + '\n' + block, 1))
    checked = subprocess.run(['nginx', '-t'])
    if checked.returncode:
        path.write_text(original)
        raise SystemExit('Nginx check failed; original configuration restored.')
    subprocess.run(['systemctl', 'reload', 'nginx'], check=True)
print('Bank matching upload proxy limit is configured.')
