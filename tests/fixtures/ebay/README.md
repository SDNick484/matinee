# eBay Browse API fixtures

Each file is `{"status", "headers", "body"}`, plus `"request"` where it was a search: what was sent.

## Recorded on 2026-12-03 from the production API

One application token request and four searches, made once with a production keyset:

- `token-success.json`: `POST https://api.ebay.com/identity/v1/oauth2/token`, client credentials, scope
  `https://api.ebay.com/oauth/api_scope`.
- `token-failure.json`: the same request with credentials that do not exist.
- `search-heat-4k.json`, `search-mad-max-fury-road-4k.json`, `search-the-dark-knight-4k.json`:
  `GET https://api.ebay.com/buy/browse/v1/item_summary/search` with `category_ids=617`, `sort=price`,
  `limit=100` and `filter=buyingOptions:{FIXED_PRICE},itemLocationCountry:US`, headers
  `X-EBAY-C-MARKETPLACE-ID: EBAY_US` and `X-EBAY-C-ENDUSERCTX: contextualLocation=country%3DUS%2Czip%3D<ZIP>`.
- `search-no-results.json`: the same search for words no listing has.
- `search-bad-token.json`: a search with a made-up token. It was recorded in a first pass whose filter also had
  `priceCurrency:USD`, which eBay ignores with a warning unless a `price` range comes with it.

Scrubbed before saving: the access token, every `seller` object (username and feedback), and the fields eBay
works out from the buyer's ZIP (`distanceFromPickupLocation`, the estimated delivery dates). The ZIP sent is shown
as 10001. Image lists and `itemHref` / `itemGroupHref` were dropped to keep the files small.

## Hand-written

- `error-429.json`, `error-500.json`: in the shape of `search-bad-token.json` (an `errors` array of `errorId`,
  `domain`, `category`, `message`). eBay was not asked to produce them.
- `search-heat-4k-edge-cases.json`: listings copied from `search-heat-4k.json` and changed, one per case the
  recorded searches did not contain: no shipping cost, no shipping options, another currency, for parts, a link
  that is not eBay's, no postal code.
