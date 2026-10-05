import os
from dotenv import load_dotenv

load_dotenv()
os.environ["DATABASE_URL"] = os.getenv("DATABASE_URL").replace("yogmath:Abhishekngasonline@#", "yogmath:Abhishekngasonline%40%23")

from app import app
app.run(port=5003, debug=True, use_reloader=False)
