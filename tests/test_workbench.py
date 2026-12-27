from io import BytesIO
from pathlib import Path
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from app import app

def test_example_to_excel():
    with TestClient(app) as client:
        paths=client.get('/api/samples').json()['samples']
        sample=next(x for x in paths if x['name']=='example-boq.pdf')
        r=client.post('/api/jobs/from-path',json={'path':sample['path'],'mode':'auto'})
        assert r.status_code==200
        job=r.json()
        assert len(job['pages'])==2 and not job['translated']
        ident=job['job_id']
        try:
            x=client.get('/api/jobs/'+ident+'/export')
            assert x.status_code==200
            book=load_workbook(BytesIO(x.content),read_only=True)
            rows=list(book.active.values)
            assert any('diffuser' in str(row).lower() for row in rows)
            assert any('810' in str(row) for row in rows)
            assert len(rows)>=14
        finally:
            client.delete('/api/jobs/'+ident)
