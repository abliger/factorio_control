from flask import Blueprint, request, jsonify

import models
from auth import login_required, admin_required, current_user
from factorio_mgr import manager

api_bp = Blueprint("api", __name__)


# ------------------------------------------------------------------
# Admin user management
# ------------------------------------------------------------------
@api_bp.route("/api/admin/users", methods=["GET"])
@admin_required
def list_users():
    return jsonify(models.list_users())


@api_bp.route("/api/admin/users", methods=["POST"])
@admin_required
def create_user():
    data = request.get_json(silent=True) or {}
    username = data.get("username", "").strip()
    password = data.get("password", "").strip()
    role = data.get("role", "user")
    allowed_days = int(data.get("allowed_days", 7))
    allowed_hours_per_day = int(data.get("allowed_hours_per_day", 24))
    if not username or not password:
        return jsonify({"error": "用户名和密码不能为空"}), 400
    if role not in ("admin", "user"):
        return jsonify({"error": "角色无效"}), 400
    ok = models.create_user(username, password, role, allowed_days, allowed_hours_per_day)
    if not ok:
        return jsonify({"error": "用户名已存在"}), 409
    models.log_action(
        current_user()["username"], "创建用户",
        f"{username}, role={role}, days={allowed_days}, hours_per_day={allowed_hours_per_day}"
    )
    return jsonify({"ok": True})


@api_bp.route("/api/admin/users/<int:user_id>", methods=["PUT"])
@admin_required
def update_user(user_id):
    data = request.get_json(silent=True) or {}
    allowed_days = data.get("allowed_days")
    allowed_hours_per_day = data.get("allowed_hours_per_day")
    password = data.get("password")
    updates = {}
    if allowed_days is not None:
        updates["allowed_days"] = int(allowed_days)
    if allowed_hours_per_day is not None:
        updates["allowed_hours_per_day"] = int(allowed_hours_per_day)
    if password:
        updates["password"] = password
    models.update_user(user_id, **updates)
    models.log_action(current_user()["username"], "修改用户", f"id={user_id}, {updates}")
    return jsonify({"ok": True})


@api_bp.route("/api/admin/users/<int:user_id>/reset", methods=["POST"])
@admin_required
def reset_user_time(user_id):
    models.reset_used_minutes(user_id)
    models.log_action(current_user()["username"], "重置时长", f"id={user_id}")
    return jsonify({"ok": True})


@api_bp.route("/api/admin/users/<int:user_id>", methods=["DELETE"])
@admin_required
def delete_user(user_id):
    target = models.get_user_by_id(user_id)
    if target and target["username"] == "abliger":
        return jsonify({"error": "不能删除默认管理员"}), 400
    models.delete_user(user_id)
    models.log_action(current_user()["username"], "删除用户", f"id={user_id}")
    return jsonify({"ok": True})


@api_bp.route("/api/admin/logs", methods=["GET"])
@admin_required
def get_logs():
    limit = request.args.get("limit", 200, type=int)
    return jsonify(models.get_logs(limit))


# ------------------------------------------------------------------
# Server control
# ------------------------------------------------------------------
@api_bp.route("/api/server/status", methods=["GET"])
@login_required
def server_status():
    return jsonify(manager.status())


@api_bp.route("/api/server/start", methods=["POST"])
@login_required
def server_start():
    user = current_user()
    data = request.get_json(silent=True) or {}
    save_name = data.get("save", "").strip()
    enabled_mods = data.get("enabled_mods", [])
    if not save_name:
        return jsonify({"error": "请选择存档"}), 400
    try:
        status = manager.start(save_name, enabled_mods, dict(user))
        return jsonify(status)
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@api_bp.route("/api/server/pause", methods=["POST"])
@login_required
def server_pause():
    try:
        return jsonify(manager.pause(dict(current_user())))
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@api_bp.route("/api/server/resume", methods=["POST"])
@login_required
def server_resume():
    try:
        return jsonify(manager.resume(dict(current_user())))
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@api_bp.route("/api/server/stop", methods=["POST"])
@login_required
def server_stop():
    try:
        return jsonify(manager.stop(save=True, user=dict(current_user())))
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@api_bp.route("/api/server/kill", methods=["POST"])
@admin_required
def server_kill():
    try:
        return jsonify(manager.force_kill(dict(current_user())))
    except Exception as e:
        return jsonify({"error": str(e)}), 400


# ------------------------------------------------------------------
# Saves
# ------------------------------------------------------------------
@api_bp.route("/api/saves", methods=["GET"])
@login_required
def list_saves():
    return jsonify(manager.list_saves())


@api_bp.route("/api/saves/upload", methods=["POST"])
@login_required
def upload_save():
    if "file" not in request.files:
        return jsonify({"error": "未找到文件"}), 400
    f = request.files["file"]
    if not f.filename:
        return jsonify({"error": "未选择文件"}), 400
    try:
        result = manager.upload_save(f, current_user()["username"])
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)}), 400


# ------------------------------------------------------------------
# Mods
# ------------------------------------------------------------------
@api_bp.route("/api/mods", methods=["GET"])
@login_required
def list_mods():
    return jsonify(manager.list_mods())


@api_bp.route("/api/mods/upload", methods=["POST"])
@login_required
def upload_mod():
    if "file" not in request.files:
        return jsonify({"error": "未找到文件"}), 400
    f = request.files["file"]
    if not f.filename:
        return jsonify({"error": "未选择文件"}), 400
    try:
        result = manager.upload_mod(f, current_user()["username"])
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@api_bp.route("/api/mods/<mod_name>", methods=["DELETE"])
@login_required
def delete_mod(mod_name):
    try:
        result = manager.delete_mod(mod_name, dict(current_user()))
        return jsonify(result)
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except Exception as e:
        return jsonify({"error": str(e)}), 400
