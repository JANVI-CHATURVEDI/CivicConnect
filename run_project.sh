python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
python manage.py migrate
python manage.py seed_demo_data --count 100
python manage.py collectstatic --noinput
python manage.py runserver
