"""مركز الحسابات، الأدوار المخصصة، الصلاحيات المؤقتة، سجل التغييرات، الإشعارات."""
import json

from flask import abort, flash, g, redirect, render_template, request, url_for

from access import ACTIONS, ALL, DEFAULTS, EXTERNAL, ROLES
from db import get_db, query
from modules import MODULES


def run(sql, args=()):
    with get_db().cursor() as c:
        c.execute(sql, args)


def notify(user_id, message):
    run("INSERT INTO notifications(user_id,message) VALUES(%s,%s)", (user_id, message[:300]))


def audit(action, target, old=None, new=None):
    """يحفظ الحقول المتغيرة فقط: {الحقل: [القديم، الجديد]}."""
    old, new = old or {}, new or {}
    keys = new if old and new else (old or new)
    diff = {k: [old.get(k), new.get(k)] for k in keys if str(old.get(k)) != str(new.get(k))}
    run("INSERT INTO audit_log(username,action,target,changes) VALUES(%s,%s,%s,%s)",
        (g.user["username"], action, target[:200], json.dumps(diff, ensure_ascii=False, default=str)))


def record_change(key, item_id, old, new):
    title = f"{MODULES[key]['one']}: {(new or old or {}).get('name') or item_id or 'جديد'}"
    action = "إضافة" if not old else "حذف" if new is None else "تعديل"
    audit(action, title, old, new)
    owner = query("SELECT MIN(id) n FROM users", one=True)["n"]
    who = {owner}
    row = {**(old or {}), **(new or {})}
    if row.get("contractor_id"):
        who.add(row["contractor_id"])
    if key == "purchase_orders" and row.get("supplier_id"):
        who |= {r["user_id"] for r in query("SELECT user_id FROM user_access WHERE supplier_id=%s", (row["supplier_id"],))}
    status = f" ({row['status']})" if row.get("status") else ""
    for user_id in who - {g.user["id"]}:
        notify(user_id, f"{g.user['username']}: {action} {title}{status}")


def load(user):
    """يضيف للمستخدم الصلاحيات المؤقتة السارية وقيد المشاريع."""
    extra = query("SELECT projects FROM account_extra WHERE user_id=%s", (user["id"],), one=True)
    user["projects"] = [int(x) for x in ((extra or {}).get("projects") or "").split()]
    temp = {r["perm"] for r in query("SELECT perm FROM temp_grants WHERE user_id=%s AND expires>NOW()", (user["id"],))}
    cap = DEFAULTS[user["role"]] if user["role"] in EXTERNAL else ALL
    user["perms"] = set(user["perms"]) | (temp & cap)


def access_of(user_id):
    return query("SELECT role,client_id,supplier_id,perms FROM user_access WHERE user_id=%s", (user_id,), one=True) or {
        "role": "employee", "client_id": None, "supplier_id": None, "perms": None}


def set_access(user_id, role, perms):
    a = access_of(user_id)
    run("REPLACE INTO user_access(user_id,role,client_id,supplier_id,perms) VALUES(%s,%s,%s,%s,%s)",
        (user_id, role, a["client_id"], a["supplier_id"], perms))


def extra_set(user_id, column, value):
    run(f"INSERT INTO account_extra(user_id,{column}) VALUES(%s,%s) ON DUPLICATE KEY UPDATE {column}=VALUES({column})",
        (user_id, value))


def compatible(current, new):
    """لا يتحول حساب داخلي إلى خارجي أو العكس، حتى لا ينكسر ربطه بسجله."""
    return current == new or (current not in EXTERNAL and new not in EXTERNAL)


def register(app):
    @app.context_processor
    def bell():
        user = g.get("user")
        return {"unread": query("SELECT COUNT(*) n FROM notifications WHERE user_id=%s AND is_read=0",
                                (user["id"],), one=True)["n"] if user else 0}

    def owner_only():
        if g.user["role"] != "owner":
            abort(403, "هذه الصفحة لمالك الشركة فقط.")

    @app.route("/center", methods=["GET", "POST"])
    def center():
        owner_only()
        f = request.form
        if request.method == "POST":
            action = f.get("action")
            first = query("SELECT MIN(id) n FROM users", one=True)["n"]
            uid = f.get("user", 0, type=int)
            if action == "role":
                name, base = f.get("name", "").strip()[:60], f.get("base")
                if not name or base not in ROLES or base == "owner":
                    abort(400, "اسم الدور ونوعه مطلوبان.")
                perms = " ".join(p for p in f.getlist("perm") if p in ALL)
                old = query("SELECT * FROM custom_roles WHERE name=%s", (name,), one=True)
                if old and old["base"] != base:
                    abort(400, "لا يمكن تغيير نوع دور موجود.")
                run("INSERT INTO custom_roles(name,base,perms) VALUES(%s,%s,%s) ON DUPLICATE KEY UPDATE perms=VALUES(perms)",
                    (name, base, perms))
                if old:  # تحديث أعضاء هذا الدور فقط
                    run("UPDATE user_access SET perms=%s WHERE user_id IN "
                        "(SELECT user_id FROM account_extra WHERE role_id=%s)", (perms, old["id"]))
                audit("حفظ دور", name, old, {"perms": perms})
            else:
                person = query("SELECT username FROM users WHERE id=%s", (uid,), one=True)
                if not person or uid == first:
                    abort(400, "اختر حسابًا غير حساب المالك.")
                current = access_of(uid)
                if action == "assign":
                    role = query("SELECT * FROM custom_roles WHERE id=%s", (f.get("role_id", 0, type=int),), one=True)
                    if not role or not compatible(current["role"], role["base"]):
                        abort(400, "هذا الدور لا يناسب نوع الحساب.")
                    set_access(uid, role["base"], role["perms"])
                    extra_set(uid, "role_id", role["id"])
                elif action == "copy":
                    source = f.get("source", 0, type=int)
                    src = access_of(source)
                    if source == first or not compatible(current["role"], src["role"]):
                        abort(400, "لا يمكن النسخ بين هذين الحسابين.")
                    set_access(uid, src["role"], src["perms"])
                    info = query("SELECT role_id,projects FROM account_extra WHERE user_id=%s", (source,), one=True) or {}
                    extra_set(uid, "role_id", info.get("role_id"))
                    extra_set(uid, "projects", info.get("projects"))
                elif action == "projects":
                    extra_set(uid, "projects", " ".join(str(int(x)) for x in f.getlist("project") if x.isdigit()) or None)
                elif action == "temp":
                    perm, hours = f.get("perm"), f.get("hours", 0, type=int)
                    if perm not in ALL or not 1 <= hours <= 720:
                        abort(400, "حدد صلاحية ومدة من 1 إلى 720 ساعة.")
                    if current["role"] in EXTERNAL and perm not in DEFAULTS[current["role"]]:
                        abort(400, "هذه الصلاحية خارج حدود دور الحساب.")
                    run("INSERT INTO temp_grants(user_id,perm,expires) VALUES(%s,%s,NOW()+INTERVAL %s HOUR)", (uid, perm, hours))
                elif action == "revoke":
                    run("DELETE FROM temp_grants WHERE user_id=%s", (uid,))
                else:
                    abort(400, "إجراء غير معروف.")
                audit("صلاحيات حساب", person["username"], current,
                      {**access_of(uid), **{k: f.getlist(k) for k in ("project", "perm", "hours") if k in f}})
                notify(uid, "حدّث مالك الشركة صلاحيات حسابك.")
            flash("تم الحفظ.")
            return redirect(url_for("center"), code=303)
        people = query("SELECT u.id,u.username,a.role,x.last_login,x.projects,r.name custom,"
                       "u.id=(SELECT MIN(id) FROM users) first,u.id IN (SELECT user_id FROM disabled_users) off,"
                       "(SELECT GROUP_CONCAT(CONCAT(perm,' حتى ',expires) SEPARATOR '، ') FROM temp_grants t "
                       "WHERE t.user_id=u.id AND expires>NOW()) temp FROM users u "
                       "LEFT JOIN user_access a ON a.user_id=u.id LEFT JOIN account_extra x ON x.user_id=u.id "
                       "LEFT JOIN custom_roles r ON r.id=x.role_id ORDER BY u.id")
        for p in people:
            p["role"] = "owner" if p["first"] else p["role"] or "employee"
        labels = {f"{k}.{a}": f"{m['title']}: {v}" for k, m in MODULES.items() for a, v in ACTIONS.items()}
        labels["reports.view"] = "التقارير: عرض"
        return render_template("center.html", people=people, labels=labels,
                               roles=query("SELECT * FROM custom_roles ORDER BY name"),
                               projects=query("SELECT id,name FROM projects ORDER BY name"))

    @app.get("/audit")
    def audit_page():
        owner_only()
        rows = query("SELECT * FROM audit_log ORDER BY id DESC LIMIT 200")
        for r in rows:
            r["changes"] = json.loads(r["changes"])
        return render_template("audit.html", rows=rows)

    @app.route("/notifications", methods=["GET", "POST"])
    def notifications():
        if request.method == "POST":
            run("UPDATE notifications SET is_read=1 WHERE user_id=%s", (g.user["id"],))
            return redirect(url_for("notifications"), code=303)
        return render_template("notifications.html", rows=query(
            "SELECT * FROM notifications WHERE user_id=%s ORDER BY id DESC LIMIT 100", (g.user["id"],)))
