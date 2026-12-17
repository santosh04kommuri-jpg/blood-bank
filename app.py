"""Flask website for the Blood Bank Inventory system.

Phase 0: only a blank home page. Routes stay thin and call other modules.
"""

from flask import Flask, render_template

app = Flask(__name__)


@app.route("/")
def home():
    """Show the Phase 0 blank page."""
    return render_template("index.html")


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
