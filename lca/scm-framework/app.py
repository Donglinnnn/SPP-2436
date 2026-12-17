from src.application import create_app
from src.config import FLASK_HOST, FLASK_PORT
from src.db import init_db
from src.recipes.install_examples import install_if_empty

init_db()
install_if_empty()
app = create_app()

if __name__ == "__main__":
    app.run(host=FLASK_HOST, port=FLASK_PORT, debug=False, use_reloader=False)
