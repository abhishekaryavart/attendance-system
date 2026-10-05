import sys
sys.path.append('.')
from app import app
from services.auth_service import _mock_schools_initial, _mock_teachers_initial, hash_password
from services.auth_service import reset_mock_teachers

# Add Gurukul
gurukul_id = 'b0000000-0000-0000-0000-000000002002'
_mock_schools_initial.append({
    'id': gurukul_id,
    'school_code': 'GPHS-999',
    'school_name': 'GURUKUL PUBLIC HIGH SCHOOL',
    'status': 'ACTIVE',
    'contact_person_name': 'Gurukul Admin',
    'official_email': 'info@gphs.edu',
    'official_phone': '9998887776',
    'address': '123 Gurukul Marg',
    'city': 'Varanasi',
    'state': 'UP',
    'pincode': '221001'
})

# Add Gurukul Teacher
_mock_teachers_initial.append({
    'id': '44444444-4444-4444-4444-444444444444',
    'school_id': gurukul_id,
    'teacher_code': 'TCH-GURU',
    'name': 'Swami Vivekananda',
    'mobile': '9998887776',
    'password_hash': hash_password('Test1234'),
    'department': 'Philosophy',
    'designation': 'Headmaster',
    'status': 'active'
})

reset_mock_teachers()

client = app.test_client()
# Login
resp = client.post('/api/auth/login', json={'teacher_code': 'TCH-GURU', 'password': 'Test1234'})
data = resp.get_json()
token = data['token']
print('Login successful for Gurukul teacher!')

# Get Profile without passing school_id globally
headers = {'Authorization': f'Bearer {token}'}
resp2 = client.get('/api/schools/profile', headers=headers)
profile = resp2.get_json()

print('--- PROFILE RESPONSE ---')
print(f"School Name: {profile['school_name']}")
print(f"Code: {profile['school_code']}")
print(f"Email: {profile['official_email']}")
print(f"Address: {profile['address']}, {profile['city']} {profile['pincode']}")
print('------------------------')
assert profile['school_name'] == 'GURUKUL PUBLIC HIGH SCHOOL'
print('Test PASS: Backend fetches correct school securely via JWT context without client-supplied IDs.')
