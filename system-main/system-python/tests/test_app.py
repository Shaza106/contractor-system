import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from app import create_app  # noqa: E402
from db import query  # noqa: E402
from modules import MODULES  # noqa: E402


class SystemTest(unittest.TestCase):
    def test_full_cycle(self):
        app = create_app({"UPLOAD_DIR": tempfile.mkdtemp()})
        c = app.test_client()

        def post(url, **data):
            with c.session_transaction() as s:
                data["csrf"] = s["csrf"]
            return c.post(url, data=data)

        self.assertEqual(c.get("/").status_code, 302)
        page = c.get("/login").get_data(as_text=True)
        self.assertIn("hero2-copy", page)
        for asset in ("fx.css", "fx.js", "img/hero.jpg", "fonts/cairo-arabic-400-normal.woff2"):
            self.assertEqual(c.get(f"/static/{asset}").status_code, 200, asset)
        self.assertEqual(post("/login", username="admin", password="test12345").status_code, 303)
        c.get("/")
        ids = {}
        order = "clients suppliers projects phases staff materials purchases expenses payments contracts logs quotes offers purchase_orders documents"
        for key in order.split():
            data = {}
            for f in MODULES[key]["fields"]:
                kind = f["kind"]
                data[f["name"]] = (
                    ids.get(f["options"], "") if kind == "ref" else f["options"][0] if kind == "sel"
                    else (io.BytesIO(b"%PDF"), "a.pdf") if kind == "file"
                    else {"money": "100", "int": "5", "pct": "40", "date": "2026-01-01"}.get(kind, "اختبار"))
            self.assertEqual(post(f"/m/{key}/0", **data).status_code, 303, key)
            self.assertEqual(c.get(f"/m/{key}?q=").status_code, 200)
            html = c.get(f"/m/{key}").get_data(as_text=True)
            ids[key] = html.split(f"/m/{key}/")[2].split("/")[0].split('"')[0]
            self.assertEqual(c.get(f"/m/{key}/{ids[key]}").status_code, 200, key)
            data.pop("file", None)
            self.assertEqual(post(f"/m/{key}/{ids[key]}", **data).status_code, 303, key)
        for url in ("/", "/reports", "/reports?csv=1", "/guide"):
            self.assertEqual(c.get(url).status_code, 200, url)
        self.assertIn("40%", c.get("/").get_data(as_text=True))
        data = {"new_client": "عميل جديد", "name": "مشروع ثان", "status": "جارٍ",
                "contract_value": "10", "budget": "5"}
        self.assertEqual(post("/m/projects/0", **data).status_code, 303)
        self.assertIn("عميل جديد", c.get("/m/clients").get_data(as_text=True))
        second = c.get("/m/projects").get_data(as_text=True).split("/m/projects/")[2].split('"')[0]
        post(f"/m/projects/{second}/delete")
        # حماية الحذف ثم الحذف بالترتيب العكسي.
        post(f"/m/projects/{ids['projects']}/delete")
        self.assertEqual(c.get(f"/m/projects/{ids['projects']}").status_code, 200)
        self.assertEqual(c.post(f"/m/logs/{ids['logs']}/delete").status_code, 400)
        for key in reversed(order.split()):
            post(f"/m/{key}/{ids[key]}/delete")
            self.assertEqual(c.get(f"/m/{key}/{ids[key]}").status_code, 404, key)

        self.roles(app, c, post)

    def roles(self, app, owner, post):
        def login(role):
            data = {"action": "save", "id": "0", "username": role + "1", "password": "test12345", "role": role}
            self.assertEqual(post("/users", **data).status_code, 303, role)
            c = app.test_client()
            c.get("/login")

            def send(url, **data):
                with c.session_transaction() as s:
                    data["csrf"] = s["csrf"]
                return c.post(url, data=data)
            self.assertEqual(send("/login", username=role + "1", password="test12345").status_code, 303)
            c.get("/")
            for url in ["/", "/users"] + [f"/m/{k}" for k in MODULES] + ["/reports"]:
                self.assertIn(c.get(url).status_code, (200, 403), (role, url))
            return c, send

        users = {r: login(r) for r in ("manager", "accountant", "employee", "contractor", "client", "supplier")}
        status = lambda role, url: users[role][0].get(url).status_code
        self.assertEqual(status("manager", "/m/staff"), 200)
        self.assertEqual(status("manager", "/m/payments"), 403)
        self.assertEqual(status("accountant", "/m/expenses/0"), 200)
        self.assertEqual(status("accountant", "/m/staff"), 403)
        self.assertEqual(status("employee", "/m/projects"), 403)
        self.assertEqual(status("supplier", "/m/clients"), 403)
        client, contractor = users["client"], users["contractor"]
        self.assertEqual(client[1]("/m/projects/0", name="بيت العميل").status_code, 303)
        pid = client[0].get("/m/projects").get_data(as_text=True).split("/m/projects/")[2].split('"')[0]
        self.assertIn("بيت العميل", contractor[0].get("/m/projects").get_data(as_text=True))
        self.assertEqual(contractor[1]("/m/quotes/0", project_id=pid, amount="900").status_code, 303)
        qid = contractor[0].get("/m/quotes").get_data(as_text=True).split("/m/quotes/")[2].split('"')[0]
        self.assertEqual(client[1](f"/m/quotes/{qid}", status="مقبول").status_code, 303)
        self.assertIn("900.00", client[0].get("/m/projects").get_data(as_text=True))
        self.assertEqual(contractor[0].get(f"/m/quotes/{qid}").status_code, 403)
        self.assertEqual(client[1](f"/m/quotes/{qid}", status="مرفوض").status_code, 403)
        self.assertEqual(users["supplier"][1]("/m/offers/0", name="إسمنت", price="6", unit="كيس").status_code, 303)
        # تخصيص صلاحيات موظف: عرض المشاريع فقط.
        page = owner.get("/users").get_data(as_text=True)
        uid = page.split("employee1</td>")[1].split("edit=")[1].split('"')[0]
        post("/users", action="save", id=uid, role="employee", custom="1", perm="projects.view")
        self.assertEqual(status("employee", "/m/projects"), 200)
        self.assertEqual(status("employee", "/m/projects/0"), 403)


    def test_login_token_survives_other_requests(self):
        folder = tempfile.mkdtemp()
        client = create_app({"UPLOAD_DIR": folder}).test_client()
        client.get("/login")
        with client.session_transaction() as s:
            token = s["csrf"]
        client.get("/favicon.ico")
        client.get("/missing-page")
        client.get("/")
        with client.session_transaction() as s:
            self.assertEqual(s["csrf"], token)
        self.assertEqual(create_app().secret_key, create_app().secret_key)
        stale = client.post("/login", data={"csrf": "old"})
        self.assertEqual(stale.status_code, 303)

    def test_account_center(self):
        app = create_app({"UPLOAD_DIR": tempfile.mkdtemp()})
        owner, staff = app.test_client(), app.test_client()

        def post(c, url, **data):
            c.get("/login")
            with c.session_transaction() as s:
                data["csrf"] = s["csrf"]
            return c.post(url, data=data)

        post(owner, "/login", username="admin", password="test12345")
        post(owner, "/users", action="save", username="center_user", password="test12345", role="employee")
        with app.app_context():
            uid = query("SELECT id FROM users WHERE username='center_user'", one=True)["id"]
        post(staff, "/login", username="center_user", password="test12345")
        self.assertEqual(staff.get("/m/projects").status_code, 403)
        self.assertEqual(staff.get("/center").status_code, 403)
        post(owner, "/center", action="temp", user=uid, perm="projects.view", hours=1)
        self.assertEqual(staff.get("/m/projects").status_code, 200)
        post(owner, "/center", action="revoke", user=uid)
        self.assertEqual(staff.get("/m/projects").status_code, 403)
        post(owner, "/center", action="role", name="مشاهد", base="employee", perm="projects.view")
        with app.app_context():
            rid = query("SELECT id FROM custom_roles WHERE name='مشاهد'", one=True)["id"]
        post(owner, "/center", action="assign", user=uid, role_id=rid)
        post(owner, "/center", action="projects", user=uid, project="999999")
        page = staff.get("/m/projects")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("/m/projects/1", page.get_data(as_text=True))
        for url in ("/center", "/audit", "/notifications"):
            self.assertEqual(owner.get(url).status_code, 200, url)
        self.assertIn("صلاحيات حسابك", staff.get("/notifications").get_data(as_text=True))

    def test_disable_account(self):
        app = create_app({"UPLOAD_DIR": tempfile.mkdtemp()})
        owner, worker = app.test_client(), app.test_client()

        def post(c, url, **data):
            c.get("/login")
            with c.session_transaction() as s:
                data["csrf"] = s["csrf"]
            return c.post(url, data=data)

        post(owner, "/login", username="admin", password="test12345")
        post(owner, "/users", action="save", username="temp_off", password="test12345", role="employee")
        with app.app_context():
            uid = query("SELECT id FROM users WHERE username='temp_off'", one=True)["id"]
        login = lambda: post(worker, "/login", username="temp_off", password="test12345").status_code
        self.assertEqual(login(), 303)
        post(owner, "/users", action="disable", id=uid)
        self.assertEqual(worker.get("/").status_code, 302)
        self.assertEqual(login(), 200)
        post(owner, "/users", action="enable", id=uid)
        self.assertEqual(login(), 303)


if __name__ == "__main__":
    unittest.main()
