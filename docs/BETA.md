# Preparing a private PriceGap report

Use the existing OPS_URL and OPS_TOKEN for the intended deployment. Keep the token and selection private. Run these steps for the operator when they supply a restaurant name and street address.

1. `python scripts/ops.py beta plan` shows the limits without provider calls. The collection budget defaults to $2 or a lower configured limit. One search and up to two model matching calls are separate. Unknown costs can escape accounting, so this is not a guaranteed invoice ceiling.
2. `python scripts/ops.py beta find "Cafe name" "Street, City, State"` makes one Google Places search. Match both the name and location. Ask if ambiguous.
3. `python scripts/ops.py beta start "SELECTION"` uses the matching signed selection within 15 minutes. Save the returned ID. The worker discovers competitors, collects menus and runs PriceGap matching. An existing active preview is reused. A real customer's claimed listing is refused.
4. `python scripts/ops.py beta status ID` checks progress. Repeat while running or matching. The first ready check saves a snapshot. Inspect partial results before sharing. For needs_review, blocked or failed runs, check the menu and worker logs before retrying. Never send outreach automatically.
5. Return the URL, ID and expiry to the operator. Anyone with the URL can read the report for 14 days from creation. No login, subscription, owner session or monitoring enrollment is granted.

Use `python scripts/ops.py beta revoke ID` for one report or `python scripts/ops.py beta revoke_all` to close all existing previews on that deployment. Revocation does not stop queued work, delete records or disable future preparation. The inactive account uses example.invalid and no usable password. A real owner can claim the business independently.

For an explicitly requested paid rerun, use `python scripts/ops.py beta rerun ID` with the most recent completed preview. This preserves the original link, uses fresh cached inputs where available and returns a separate preview ID. Repeating the same command reuses that successor.
