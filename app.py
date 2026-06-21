import os
from flask import Flask, redirect, render_template, url_for

import config
import models
from auth import auth_bp, login_required, admin_required
from api import api_bp

app = Flask(__name__, template_folder="templates", static_folder="static")
app.secret_key = config.SECRET_KEY
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024  # 500 MB upload limit

models.init_db()
models.start_account_timer()

app.register_blueprint(auth_bp)
app.register_blueprint(api_bp)


@app.route("/")
def index():
    return redirect(url_for("dashboard"))


@app.route("/login")
def login_page():
    return render_template("login.html")


@app.route("/dashboard")
@login_required
def dashboard():
    return render_template("dashboard.html")


@app.route("/admin")
@admin_required
def admin_page():
    return render_template("admin.html")


if __name__ == "__main__":
    app.run(host=config.APP_HOST, port=config.APP_PORT, debug=False, threaded=True)
