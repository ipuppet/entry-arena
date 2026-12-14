"""WSGI entry point for Gunicorn and the Flask development server."""

from pathlib import Path

# Load backend/.env before importing the app: Config reads environment variables
# at import time and WSGI servers do not use the Flask CLI's dotenv handling.
try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:  # pragma: no cover
    pass

from app import create_app

app = create_app()

if __name__ == "__main__":  # pragma: no cover
    # Never enable Werkzeug's interactive debugger implicitly.
    app.run(host="127.0.0.1", debug=False)
