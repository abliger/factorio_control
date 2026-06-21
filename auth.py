from functools import wraps
from flask import Blueprint, request, session, jsonify
from werkzeug.security import check_password_hash

import models

auth_bp = Blueprint("auth", __name__)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return jsonify({"error": "请先登录"}), 401
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return jsonify({"error": "请先登录"}), 401
        user = models.get_user_by_id(session["user_id"])
        if not user or user["role"] != "admin":
            return jsonify({"error": "需要管理员权限"}), 403
        return view(*args, **kwargs)
    return wrapped


def current_user():
    if "user_id" in session:
        return models.get_user_by_id(session["user_id"])
    return None


@auth_bp.route("/api/auth/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    username = data.get("username", "").strip()
    password = data.get("password", "")
    user = models.get_user_by_username(username)
    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify({"error": "用户名或密码错误"}), 401
    session["user_id"] = user["id"]
    session["username"] = user["username"]
    session["role"] = user["role"]
    models.log_action(username, "登录", "")
    return jsonify({
        "id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "allowed_days": user["allowed_days"],
        "allowed_hours_per_day": user["allowed_hours_per_day"],
        "used_minutes_total": user["used_minutes_total"],
    })


@auth_bp.route("/api/auth/logout", methods=["POST"])
@login_required
def logout():
    user = current_user()
    if user:
        models.log_action(user["username"], "登出", "")
    session.clear()
    return jsonify({"ok": True})


@auth_bp.route("/api/auth/me")
@login_required
def me():
    user = current_user()
    if not user:
        session.clear()
        return jsonify({"error": "用户不存在"}), 401
    return jsonify({
        "id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "allowed_days": user["allowed_days"],
        "allowed_hours_per_day": user["allowed_hours_per_day"],
        "used_minutes_total": user["used_minutes_total"],
    })
