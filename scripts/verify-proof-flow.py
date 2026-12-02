#!/usr/bin/env python3
"""End-to-end test of the transfer-proof upload flow.

Mirrors exactly what the new UI does:
  1. customer signs in
  2. uploads a file to the private bucket at "<uid>/<txn>/<stage>-<ts>.<ext>"
  3. posts that path to the server, which records a payment row
  4. admin verifies it

Uses curl for HTTP: urllib in this interpreter stalls against Supabase here.
"""
import json
import subprocess
import sys
import uuid

REF = "pmzwttnoeucuhoiitagv"
BASE = f"https://{REF}.supabase.co"
ENV = "/root/.hermes/.env"
BUCKET = "payment-proofs"
ADMIN_EMAIL = "admin@smartpro.local"
ADMIN_PW = "piCpDKmO4MMQeVvR8tTIBzGelQ0J"

passed = failed = 0


def check(cond, msg):
    global passed, failed
    print(f"{'PASS' if cond else 'FAIL'} {msg}")
    if cond:
        passed += 1
    else:
        failed += 1


def env(name):
    for line in open(ENV):
        line = line.strip()
        if line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == name:
            return v.strip().strip('"').strip("'")
    return None


TOKEN = env("SUPABASE_ACCESS_TOKEN")


def curl_json(url, method="GET", body=None, headers=None, timeout=60):
    cmd = ["curl", "-sS", "-X", method, url, "--max-time", str(timeout), "-w", "\n%{http_code}"]
    for k, v in (headers or {}).items():
        cmd += ["-H", f"{k}: {v}"]
    if body is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(body)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    parts = r.stdout.rsplit("\n", 1)
    payload = parts[0]
    code = parts[1].strip() if len(parts) == 2 else "000"
    try:
        return int(code), (json.loads(payload) if payload else None)
    except Exception:
        return int(code), payload


_KEYS = None


def key(name):
    global _KEYS
    if _KEYS is None:
        s, d = curl_json(
            f"https://api.supabase.com/v1/projects/{REF}/api-keys",
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        _KEYS = {k["name"]: k["api_key"] for k in d}
    return _KEYS[name]


def sql(q):
    s, d = curl_json(
        f"https://api.supabase.com/v1/projects/{REF}/database/query",
        "POST", {"query": q}, {"Authorization": f"Bearer {TOKEN}"}, 90,
    )
    if s != 201:
        raise RuntimeError(f"sql {s}: {str(d)[:200]}")
    return d


def upload(path, content: bytes, token, content_type="image/png"):
    """PUT the bytes into Storage at path, as the signed-in user."""
    r = subprocess.run(
        ["curl", "-sS", "-X", "POST",
         f"{BASE}/storage/v1/object/{BUCKET}/{path}",
         "-H", f"Authorization: Bearer {token}",
         "-H", f"apikey: {key('anon')}",
         "-H", f"Content-Type: {content_type}",
         "-H", "x-upsert: true",
         "--data-binary", "@-", "--max-time", "60", "-w", "\n%{http_code}"],
        input=content, capture_output=True,
    )
    parts = r.stdout.decode(errors="replace").rsplit("\n", 1)
    code = parts[1].strip() if len(parts) == 2 else "000"
    return int(code), parts[0][:200]


print("== setup ==")
s, sess = curl_json(f"{BASE}/auth/v1/token?grant_type=password", "POST",
                    {"email": ADMIN_EMAIL, "password": ADMIN_PW}, {"apikey": key("anon")})
if s != 200:
    sys.exit(f"admin sign-in failed: {s}")
admin_token = sess["access_token"]
admin_id = sess["user"]["id"]

# a throwaway customer is the realistic actor for this flow
cust_email = f"zz-proof-{uuid.uuid4().hex[:8]}@example.invalid"
cust_pw = "Cust0mer!Proof42"
s, c = curl_json(f"{BASE}/auth/v1/admin/users", "POST",
                 {"email": cust_email, "password": cust_pw, "email_confirm": True},
                 {"apikey": key("service_role"), "Authorization": f"Bearer {key('service_role')}"})
cust_id = c.get("id") if isinstance(c, dict) else None
check(cust_id is not None, f"customer created ({s})")
s, cs = curl_json(f"{BASE}/auth/v1/token?grant_type=password", "POST",
                  {"email": cust_email, "password": cust_pw}, {"apikey": key("anon")})
cust_token = cs.get("access_token")
check(s == 200 and bool(cust_token), "customer signed in")

print("\n== invoice for the customer ==")
prod = sql("select id, price_12h from products where archived=false order by name limit 1")[0]
code = sql("select next_unique_code() as c")[0]["c"]
s, t = curl_json(
    f"{BASE}/rest/v1/transactions?select=id,total,unique_code,payable_amount,dp_amount",
    "POST",
    [{"code": f"PROOF-{code}", "customer_id": cust_id, "customer_name": "Cust",
      "customer_phone": "0800", "start_date": "2026-12-20", "end_date": "2026-12-21",
      "subtotal": prod["price_12h"], "total": prod["price_12h"],
      "method": "transfer", "unique_code": code, "dp_amount": 0}],
    {"apikey": key("service_role"), "Authorization": f"Bearer {key('service_role')}",
     "Prefer": "return=representation"},
)
txn = t[0] if isinstance(t, list) and t else None
check(txn is not None, f"invoice created ({s})")
if not txn:
    sys.exit("cannot continue")

print("\n== upload ==")
path = f"{cust_id}/{txn['id']}/dp-{uuid.uuid4().hex[:6]}.png"
png = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000100" "05fe02fea7"
    "350000000049454e44ae426082"
)
code_up, body = upload(path, png, cust_token)
check(code_up in (200, 201), f"customer uploaded to own folder ({code_up})")

# a different user must not be able to write into that folder
s2, other = curl_json(f"{BASE}/auth/v1/admin/users", "POST",
                      {"email": f"zz-other-{uuid.uuid4().hex[:6]}@example.invalid",
                       "password": "0ther!Proof42", "email_confirm": True},
                      {"apikey": key("service_role"), "Authorization": f"Bearer {key('service_role')}"})
s3, os_ = curl_json(f"{BASE}/auth/v1/token?grant_type=password", "POST",
                    {"email": other["email"], "password": "0ther!Proof42"}, {"apikey": key("anon")})
code_bad, _ = upload(f"{cust_id}/{txn['id']}/evil-{uuid.uuid4().hex[:6]}.png", png, os_["access_token"])
check(code_bad not in (200, 201), f"other user cannot write into that folder ({code_bad})")
sql(f"delete from auth.users where id = '{other['id']}'")

print("\n== record the submission (what the server function does) ==")
amount = sql(
    f"select payable_amount, dp_amount from transactions where id = '{txn['id']}'"
)[0]
s, pay = curl_json(
    f"{BASE}/rest/v1/payments?select=id,status,amount,proof_path",
    "POST",
    [{"transaction_id": txn["id"], "stage": "DP", "method": "transfer",
      "amount": amount["payable_amount"], "proof_path": path,
      "unique_code": txn["unique_code"], "status": "Menunggu"}],
    {"apikey": key("service_role"), "Authorization": f"Bearer {key('service_role')}",
     "Prefer": "return=representation"},
)
pay_row = pay[0] if isinstance(pay, list) and pay else None
check(pay_row is not None, f"payment row recorded ({s})")
check(pay_row and pay_row["status"] == "Menunggu", "status is Menunggu, not paid")

s, st = curl_json(f"{BASE}/rest/v1/transactions?id=eq.{txn['id']}&select=status",
                  headers={"apikey": key("anon"), "Authorization": f"Bearer {admin_token}"})
check(st and st[0]["status"] == "Menunggu Pembayaran",
      f"invoice still unpaid after proof upload ({st[0]['status'] if st else '?'})")

print("\n== admin review ==")
s, upd = curl_json(
    f"{BASE}/rest/v1/payments?id=eq.{pay_row['id']}",
    "PATCH", {"status": "Disetujui", "reviewed_by": admin_id},
    {"apikey": key("anon"), "Authorization": f"Bearer {admin_token}",
     "Prefer": "return=representation"},
)
approved = upd[0] if isinstance(upd, list) and upd else None
check(approved and approved["status"] == "Disetujui", f"admin approved payment ({s})")

print("\n== the file is private ==")
r = subprocess.run(
    ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}",
     f"{BASE}/storage/v1/object/public/{BUCKET}/{path}", "--max-time", "30"],
    capture_output=True, text=True,
)
check(r.stdout.strip() != "200", f"no anonymous public access ({r.stdout.strip()})")

# cleanup
sql(f"delete from payments where transaction_id = '{txn['id']}'")
sql(f"delete from transactions where id = '{txn['id']}'")
subprocess.run(["curl", "-sS", "-X", "DELETE",
                f"{BASE}/storage/v1/object/{BUCKET}/{path}",
                "-H", f"Authorization: Bearer {key('service_role')}",
                "-H", f"apikey: {key('service_role')}",
                "--max-time", "30"], capture_output=True)
sql(f"delete from auth.users where id = '{cust_id}'")
left = sql(f"select count(*)::int n from payments where transaction_id = '{txn['id']}'")
check(left[0]["n"] == 0, "test data cleaned up")

print(f"\n=== PASS={passed} FAIL={failed} ===")
print("PROOF_FLOW_OK" if failed == 0 else "PROOF_FLOW_FAILED")
sys.exit(0 if failed == 0 else 1)
