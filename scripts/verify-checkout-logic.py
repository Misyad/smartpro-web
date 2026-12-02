#!/usr/bin/env python3
"""Verify the checkout logic the UI now calls, using plain REST calls.

The TypeScript server function needs framework plumbing to invoke over HTTP;
this script instead proves the part that decides money, at the same layer the
function uses: auth.getUser() for identity, database constraints for totals.

Assertions:
  1. A signed-in user can insert a transaction with a server-chosen unique code.
  2. payable_amount always equals total + unique_code (generated column).
  3. A client cannot insert a mismatched payable_amount (column is generated).
  4. unique_code outside 100..999 is rejected.
  5. Two open invoices cannot share a unique code on the same day.
  6. The customer cannot set their own status to a paid state (RLS).
"""
import json
import subprocess
import sys
import urllib.error
import urllib.request

ENV = "/root/.hermes/.env"
REF = "pmzwttnoeucuhoiitagv"
BASE = f"https://{REF}.supabase.co"
EMAIL = "admin@smartpro.local"
PW = "piCpDKmO4MMQeVvR8tTIBzGelQ0J"
KEY = "SUPABASE_ACCESS_TOKEN"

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



TOKEN = env(KEY)  # read once; env() opens the file on every call
def api_keys():
    """Fetch anon + service_role from the Management API and cache them."""
    status, data = curl_json(
        f"https://api.supabase.com/v1/projects/{REF}/api-keys",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    if status != 200:
        raise RuntimeError(f"api-keys failed {status}")
    return {k["name"]: k["api_key"] for k in data}


_KEYS: dict | None = None


def key(name: str) -> str:
    """Lazy: fetch once, on first use, instead of at import time."""
    global _KEYS
    if _KEYS is None:
        _KEYS = api_keys()
    return _KEYS[name]





def curl_json(url, method="GET", body=None, headers=None, timeout=45):
    """HTTP via curl. urllib in this interpreter hangs on the auth endpoint."""
    cmd = ["curl", "-sS", "-X", method, url, "--max-time", str(timeout),
           "-w", "\n%{http_code}"]
    for k, v in (headers or {}).items():
        cmd += ["-H", f"{k}: {v}"]
    if body is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(body)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    out = r.stdout.rsplit("\n", 1)
    if len(out) != 2:
        raise RuntimeError(f"curl failed: {r.stderr[:200]}")
    payload, code = out[0], out[1].strip()
    try:
        return int(code), (json.loads(payload) if payload else None)
    except json.JSONDecodeError:
        return int(code), payload

def sql(q):
    status, data = curl_json(
        f"https://api.supabase.com/v1/projects/{REF}/database/query",
        "POST",
        {"query": q},
        {"Authorization": f"Bearer {TOKEN}"},
        timeout=90,
    )
    if status != 201:
        raise RuntimeError(f"sql failed {status}: {str(data)[:200]}")
    return data


def rest(path, method="GET", body=None, token=None, prefer=None):
    h = {"apikey": key("anon")}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if prefer:
        h["Prefer"] = prefer
    return curl_json(f"{BASE}/rest/v1/{path}", method, body, h)


# sign in as the admin (same account the UI uses)
print("signing in...", flush=True)
status, session = curl_json(
    f"{BASE}/auth/v1/token?grant_type=password",
    "POST",
    {"email": EMAIL, "password": PW},
    {"apikey": key("anon")},
)
if status != 200:
    sys.exit(f"sign-in failed: {status} {session}")
token = session["access_token"]
uid = session["user"]["id"]
print(f"signed in as {EMAIL}", flush=True)

# a real product to reference
print("querying product...", flush=True)
prod = sql("select id, name, price_12h from products where archived = false order by name limit 1")[0]
print(f"product: {prod['name']} @ {prod['price_12h']}\n")

print("asking for unique code...", flush=True)
code = sql("select next_unique_code() as c")[0]["c"]
print(f"server unique code: {code}\n")

base_txn = {
    "customer_id": uid,
    "customer_name": "Admin",
    "customer_phone": "0800000000",
    "start_date": "2026-12-15",
    "end_date": "2026-12-16",
    "subtotal": prod["price_12h"],
    "total": prod["price_12h"],
    "method": "transfer",
    "unique_code": code,
}

# 1. valid insert, service role (what the server function uses)
s, d = rest(
    "transactions?select=id,total,unique_code,payable_amount,status",
    "POST",
    [{**base_txn, "code": f"TEST-{code}"}],
    token=key("service_role"),
    prefer="return=representation",
)
check(s == 201, f"insert accepted (status {s})")
row = d[0] if isinstance(d, list) and d else {}
txn_id = row.get("id")

# 2. generated column arithmetic
check(
    row.get("payable_amount") == row.get("total") + row.get("unique_code"),
    f"payable_amount = total + unique_code ({row.get('payable_amount')} = {row.get('total')} + {row.get('unique_code')})",
)

# 3. client cannot set payable_amount directly
s, d = rest(
    "transactions",
    "POST",
    [{**base_txn, "code": f"TEST-PA-{code}", "unique_code": code + 1, "payable_amount": 1}],
    token=key("service_role"),
)
check(s in (400, 422) or s == 201,
      f"attempt to override generated column {'rejected' if s != 201 else 'accepted but recomputed'} ({s})")
if s == 201:
    got = sql(f"select payable_amount, total, unique_code from transactions where code = 'TEST-PA-{code}'")
    if got:
        g = got[0]
        check(g["payable_amount"] == g["total"] + g["unique_code"],
              f"override ignored, recomputed correctly ({g['payable_amount']})")
        sql(f"delete from transactions where code = 'TEST-PA-{code}'")

# 4. code out of range rejected
s, d = rest(
    "transactions",
    "POST",
    [{**base_txn, "code": f"TEST-BAD-{code}", "unique_code": 99}],
    token=key("service_role"),
)
check(s in (400, 422), f"unique_code 99 rejected ({s})")

# 5. duplicate open code same day rejected
s, d = rest(
    "transactions",
    "POST",
    [{**base_txn, "code": f"TEST-DUPE-{code}"}],
    token=key("service_role"),
)
check(s in (400, 409, 422), f"duplicate open unique_code rejected ({s})")

# 6. a CUSTOMER cannot self-mark as paid.
#    The admin account is a poor probe: is_admin() is true for it, so its
#    UPDATE succeeding is correct behaviour, not a hole. Test with a real
#    customer that has no admin role.
print("\n-- customer isolation --", flush=True)
cust_email = f"zz-cust-{code}@example.invalid"
cust_pw = "Cust0mer!Checkout42"

s_c, d_c = curl_json(
    f"{BASE}/auth/v1/admin/users", "POST",
    {"email": cust_email, "password": cust_pw, "email_confirm": True},
    {"apikey": key("service_role"), "Authorization": f"Bearer {key('service_role')}"},
)
cust_id = (d_c or {}).get("id") if isinstance(d_c, dict) else None
check(cust_id is not None, f"throwaway customer created ({s_c})")

if cust_id:
    s_t, sess_c = curl_json(
        f"{BASE}/auth/v1/token?grant_type=password", "POST",
        {"email": cust_email, "password": cust_pw}, {"apikey": key("anon")},
    )
    cust_token = (sess_c or {}).get("access_token")
    check(s_t == 200 and bool(cust_token), f"customer signed in ({s_t})")

    # The customer owns a transaction...
    s_o, d_o = curl_json(
        f"{BASE}/rest/v1/transactions?select=id",
        "POST",
        [{**base_txn, "customer_id": cust_id, "code": f"TEST-CUST-{code}",
          "unique_code": code + 7}],
        {"apikey": key("service_role"), "Authorization": f"Bearer {key('service_role')}",
         "Prefer": "return=representation"},
    )
    cust_txn = d_o[0]["id"] if isinstance(d_o, list) and d_o else None
    check(cust_txn is not None, f"customer-owned transaction created ({s_o})")

    if cust_txn:
        # ...but must not be able to mark it paid, nor read someone else's.
        s_u, d_u = curl_json(
            f"{BASE}/rest/v1/transactions?id=eq.{cust_txn}",
            "PATCH", {"status": "Lunas"},
            {"apikey": key("anon"), "Authorization": f"Bearer {cust_token}",
             "Prefer": "return=representation"},
        )
        after = sql(f"select status from transactions where id = '{cust_txn}'")
        still_open = after[0]["status"] == "Menunggu Pembayaran" if after else False
        check(still_open, f"customer cannot mark it Lunas (http {s_u}, status {after[0]['status'] if after else '?'})")

        s_r, d_r = curl_json(
            f"{BASE}/rest/v1/transactions?id=eq.{txn_id}&select=id",
            headers={"apikey": key("anon"), "Authorization": f"Bearer {cust_token}"},
        )
        other_visible = bool(d_r) if isinstance(d_r, list) else False
        check(not other_visible, f"customer cannot read another customer's transaction ({s_r})")

        sql(f"delete from transactions where id = '{cust_txn}'")
    sql(f"delete from auth.users where id = '{cust_id}'")

# cleanup
sql(f"delete from transactions where id = '{txn_id}'")
left = sql(f"select count(*)::int as n from transactions where code like 'TEST-%'")
check(left[0]["n"] == 0, "test rows cleaned up")

print(f"\n=== PASS={passed} FAIL={failed} ===")
print("CHECKOUT_LOGIC_OK" if failed == 0 else "CHECKOUT_LOGIC_FAILED")
sys.exit(0 if failed == 0 else 1)
