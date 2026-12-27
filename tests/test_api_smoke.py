import os, tempfile, sys
from pathlib import Path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Keep this smoke test isolated from the user's real data.
tmp = tempfile.TemporaryDirectory()
os.environ['DB_PATH'] = str(Path(tmp.name) / 'api-test.sqlite3')
from fastapi.testclient import TestClient
from backend.main import app

with TestClient(app) as client:
    assert client.get('/').status_code == 200
    assert client.get('/api/health').json()['status'] == 'ok'
    payload = {'record': {
        'skill':'writing','test_name':'Smoke Task 2','test_date':'2026-12-21',
        'task_type':'Task 2','reported_band':6.5,'band_source':'teacher',
        'criterion_scores':[{'criterion_code':'TR','score':6.0,'score_source':'teacher'}],
        'feedback_issues':[],'extraction_engine':'manual_entry',
        'extraction_confidence':'high','needs_verification':False,
        'verification_summary':'Manual smoke test'
    }}
    saved = client.post('/api/tests', json=payload)
    assert saved.status_code == 200, saved.text
    test_id = saved.json()['id']
    assert client.get('/api/tests').json()['items'][0]['id'] == test_id
    assert client.get('/api/tests/' + test_id).status_code == 200
    assert client.get('/api/analytics').json()['total_tests'] == 1
    backup = client.get('/api/backup')
    assert backup.status_code == 200
    assert client.delete('/api/tests/' + test_id).status_code == 200
    assert client.get('/api/tests/' + test_id).status_code == 404
print('PASS: API smoke test (home, health, create, list, detail, analytics, backup, delete)')
tmp.cleanup()
