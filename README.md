# Fit

A self-hosted dashboard for your own WHOOP data: recovery, sleep, strain and workouts, kept in a database you own.

![Fit with demo data](docs/dashboard.png)

Fit signs in to WHOOP's official API, copies your full history once, then checks for new data every 15 minutes. It's Python's
standard library, SQLite and plain JavaScript: no packages, no build step, no analytics.

**Try it first.** Made-up data, no WHOOP account needed:

```sh
python dev/dev_run.py      # then open http://127.0.0.1:8771/
```

## What it adds

- **Morning verdict**: Push, Train as normal, Keep it easy or Rest, with the reasons and the rules shown on the page.
- **HRV band**: your 7-day average against your own 60-day normal, plus a flag for unusually jumpy weeks.
- **Sleep debt and regularity**: a weighted 14-night debt, a bedtime target, a Sleep Regularity Index and 12-week heatmaps.
- **Body signals**: flags several signals leaving your normal range together, which can show up before you feel ill.
- **Tags and notes**: log what you did each day, or import the `journal_entries.csv` from a WHOOP data export.
- **Data health**: missed syncs, gaps and unscored days, so you know when not to trust a number.
- **CSV export** of everything, and a flat JSON feed for **Home Assistant**.
- Works as a Home Screen app on a phone.

This is a hobby project, not medical advice.

## Set it up

### 1. Create a WHOOP app

In the [WHOOP developer dashboard](https://developer-dashboard.whoop.com), create an app with the `offline` scope and all the `read:*`
scopes. Its redirect URL must match `WHOOP_REDIRECT_URI` below exactly, for example `https://fit.example.com/auth/callback`.

### 2. Configure

```sh
cp fit.env.example fit.env      # then fill it in; git ignores this file
chmod 600 fit.env
```

| Setting | What it does |
|---|---|
| `WHOOP_CLIENT_ID`, `WHOOP_CLIENT_SECRET` | From your WHOOP app |
| `WHOOP_REDIRECT_URI` | Your address plus `/auth/callback` |
| `FIT_ALLOW` | Addresses or ranges allowed to use Fit, separated by commas. Everyone else gets a 403. Default `127.0.0.1` |
| `FIT_TUNNEL` | Addresses in `FIT_ALLOW` that belong to a Cloudflare tunnel. Requests from them must carry a Cloudflare Access header |
| `FIT_HA` | Home Assistant's address. It can read `/api/ha` and nothing else |
| `FIT_PORT`, `FIT_DB` | Port (default 8099) and database path |

### 3. Run it

**Docker**

```sh
docker compose up -d --build
```

The port is published on this machine only. To open it to your network, change `127.0.0.1:8099:8099` in `compose.yaml` and add your
devices to `FIT_ALLOW`.

**systemd**: run `deploy/install.sh` as root from a copy of this folder.

Then open Fit and choose **Connect WHOOP**. The first sync copies your whole history and can take a few minutes.

## Keep it private

**Fit has no login of its own.** It relies on `FIT_ALLOW` and on whatever you put in front of it.

- Don't forward its port to the internet. For access away from home, use a VPN, or a tunnel with a login in front such as
  Cloudflare Access.
- For a Cloudflare tunnel, list the connector's address in both `FIT_ALLOW` and `FIT_TUNNEL`. Fit checks that the Access header is
  there but doesn't verify its signature, so the Access policy is what protects you.
- The database holds your health data and your WHOOP sign-in tokens. Treat it and its backups like a password file.
- Fit keeps no access log, and it talks only to WHOOP.

## Home Assistant

`GET /api/ha` returns flat JSON (verdict, recovery, HRV band, sleep debt, bedtime target and more) for REST sensors:

```yaml
rest:
  - resource: http://fit.example.lan:8099/api/ha
    scan_interval: 900
    sensor:
      - name: Fit recovery
        value_template: "{{ value_json.recovery }}"
```

## Files

| File | Purpose |
|---|---|
| `app.py` | Web server and routes |
| `whoop.py` | WHOOP sign-in, API and sync |
| `store.py` | SQLite schema, queries and migrations |
| `analytics.py` | Verdict, HRV band, sleep debt, body signals, data health |
| `static/` | The dashboard |
| `dev/` | Demo data and a local runner |

Run the tests with `python -m unittest discover tests`.

## License

[MIT](LICENSE). Fit is not affiliated with or endorsed by WHOOP. WHOOP is a trademark of its owner.
