"""Read your app's own record and the catalog it may use, with the app's secret key.

Run from your server:
RHOVER_SECRET_KEY=rho_test_sk_... RHOVER_BASE_URL=<sandbox API origin> python catalog.py
"""

from rhover import Rhover

with Rhover() as rhover:  # reads RHOVER_SECRET_KEY (and RHOVER_BASE_URL for the sandbox)
    app = rhover.app.get()
    print(f"{app['name']}: {app['status']} ({app['mode']}), up to {app['requestsPerMinute']} requests a minute")

    for profession in rhover.profession.list()["items"]:
        areas = rhover.specialty.list({"profession": profession["id"]})["items"]
        places = rhover.jurisdiction.list({"profession": profession["id"]})["items"]
        print(f"{profession['label']}: {len(areas)} practice areas in {len(places)} jurisdictions")
        for area in areas:
            print(f"  {area['id']}  {area['label']}")

    for fee in rhover.introduction.fee.list()["items"]:
        amount = f"{fee['amount'] / 100:.2f} {fee['currency']}" if fee["currency"] else "no fee"
        print(f"  introduction fee, {fee['label']}: {amount} ({fee['state']})")
