# Watching eBay prices for wanted movies

A want with a physical format (4K UHD, Blu-ray, 3D Blu-ray, DVD or VHS) can carry a target price, shipping included.
When eBay is set up, Matinee looks for that film on eBay once a night, and right away when you save a new target or
change the format, and shows the cheapest matching listing on the Wanted list and on the title page: the total with
shipping, the listing's title and condition, the price and shipping, where it ships from, and a **View on eBay**
link. A listing at or under your target is lit. Everything here is editor-only: the public pages and the public
`/api` never carry a target or a listing.

Only Buy It Now listings located in the US count, in US dollars, with a shipping cost eBay can quote to your ZIP.
"Ships from" is the first three digits of the seller's ZIP code ("ZIP 333**"), which is all eBay's search gives.

## What is stored

For each watched want, Matinee stores one listing's public details: the eBay item ID, its title, price, shipping
cost, condition, item location (the ZIP prefix) and listing URL, and when it was checked. Once a price drop has been announced it also keeps, per want, the item ID and lowest total announced, and when,
so a listing is announced once. It stores no seller
username or any other eBay user data, and never logs or returns any. That is why the app is exempt from eBay's
Marketplace Account Deletion notifications.

## 1. Get an eBay developer key

1. Sign in at [developer.ebay.com](https://developer.ebay.com) with an eBay account and join the developer program
   (free).
2. Under **Application Keys**, create a keyset for **Production**. A sandbox keyset answers with made-up listings.
3. eBay asks production keysets about **Marketplace Account Deletion** notifications. Choose the exemption: the app
   does not store eBay user data (see above).
4. Copy the keyset's **App ID (Client ID)** and **Cert ID (Client Secret)**. The Cert ID is a secret.

Matinee uses only the client-credentials token (scope `https://api.ebay.com/oauth/api_scope`) and the Browse API's
item search; no eBay user signs in.

## 2. Settings

As root on the host, add the three settings to `/etc/conf.d/matinee` (the installer adds them empty):

```sh
vim /etc/conf.d/matinee
```

```sh
EBAY_CLIENT_ID=YourName-Matinee-PRD-0a1b2c3d4-e5f6a7b8
EBAY_CLIENT_SECRET=PRD-0a1b2c3d4e5f-0a1b-2c3d-4e5f-0a1b
EBAY_SHIP_ZIP=10001
```

- `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET`: the keyset. Either one empty turns price watching off everywhere.
- `EBAY_SHIP_ZIP`: your five-digit ZIP code, so eBay can quote shipping to you. It is sent to eBay in a request
  header only; Matinee never logs it or shows it. Without it, listings whose shipping eBay calculates from the
  buyer's address may have no cost and are left out.

Then restart the app so the check on save sees them:

```sh
rc-service matinee restart
```

## 3. The nightly check

`/etc/periodic/daily/matinee-refresh` reads `/etc/conf.d/matinee` itself and runs `ops/check_prices.py` when
`EBAY_CLIENT_ID` is set. It checks every watched want, the oldest check first, with one token and a pause between
searches, and writes one line to `/var/log/ops.log`:

```
[2026-12-03T04:10:12] eBay price check: 6 checked, 5 with a listing, 1 with none, 0 errors.
```

A title eBay could not answer adds a line with its id, the HTTP status and eBay's error id; the run goes on to the
next title. A refused key, or eBay's daily quota being used up, ends the run early. The next night tries again, and
a listing found before is kept until a check succeeds.

To run it now, as root (after a plain install that ha-deploy has not adopted, the path is `/opt/matinee/ops/` without `current`):

```sh
python3 /opt/matinee/current/ops/check_prices.py
tail /var/log/ops.log
```

## 4. Getting told

With `HA_PRICE_WEBHOOK_URL` set, Home Assistant is told when the cheapest listing's total is at or under the target,
once per deal: a new listing is announced, the same listing again only when its price has dropped further, and the
same listing at the same price the next night is not. The event, an example automation for a phone notification and
the rule in full are in [home-assistant.md](home-assistant.md), section 8. Nothing is sent, and nothing is
remembered as sent, while the setting is empty; a notification Home Assistant did not take is sent again by the next
check. The webhook URL is a secret: add it to `/etc/conf.d/matinee` like the eBay settings and run
`rc-service matinee restart`.

## How a listing is matched

Matinee searches eBay's DVDs & Blu-ray Discs category (Movies & TV for VHS) for the title and a format word
("Heat 4K"), cheapest total first, and keeps a listing only when:

- its title names the film on its own: "Heat (4K / Blu-ray + Digital) New" is Heat, "Red Heat (1988)" and "In the
  Heat of the Night" are not, and "The Dark Knight Rises" is not The Dark Knight;
- it names no year before the film's release;
- it names the wanted format (4K UHD: `4K`, `UHD` or `Ultra HD`);
- it is not packaging or a code only (`slipcover only`, `digital code`, `no disc`, `poster` and the like), not a
  "you pick" lot, and not for parts;
- its price and shipping are in US dollars.

The cheapest of those is shown. Any edition counts, and a different film with exactly the same title can still
match; the listing's title is always shown so you can tell.
