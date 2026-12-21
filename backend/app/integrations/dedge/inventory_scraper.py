"""Download the Channel Manager "Rooms" planning export from D-EDGE / Availpro
and process it into cm_inventory_processed.db - automating what the "Process
CM" modal previously required by hand (download the Excel export from
https://extranet.availpro.com/Planning/Monthly?hotelId=22255&language=en,
upload it, click Process CM).

The extranet's own "Export" button POSTs exportType=excel&start=...&end=... to
Planning/Monthly/Export, which redirects to a token URL that streams back the
.xlsx. We replicate that POST with an in-page `fetch()` (run via
`execute_async_script`) so it runs inside the already-authenticated browser
tab rather than a separate Python HTTP client.

bar_updater.py's ensure_logged_in() only checks session validity against the
pricing-grid page (Plannings/.../pricinggrid/apply), which - inconsistently
with the rest of the site - does NOT enforce the "new device" check the way
Planning/Monthly does. So a session that looks valid there can still bounce
to the device-verification page the moment we load Planning/Monthly. We check
again after navigating there and, same as ensure_logged_in, block for a human
to enter the emailed code in the visible browser window if needed.

Login reuses bar_updater.py's D-EDGE session handling (persistent Chrome
profile so the "new device" email code is only needed once).
"""

import base64
import os
from datetime import datetime, timedelta

from selenium.common.exceptions import UnexpectedAlertPresentException
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from ...inventory.channel_manager_processor import process_cm_inventory
from .bar_updater import (
    DEFAULT_PROFILE_DIR,
    HOTEL_ID,
    _dismiss_unexpected_alert,
    _dump_login_diagnostics,
    _perform_login,
    _wait_for_device_authorization,
    ensure_logged_in,
    log,
    resolve_headless,
    setup_driver,
    wait_for_page_load,
)

PLANNING_URL = f"https://extranet.availpro.com/Planning/Monthly?hotelId={HOTEL_ID}&language=en"
EXPORT_URL = "https://extranet.availpro.com/Planning/Monthly/Export"

ROOMS_FILTER_TEXT_SELECTOR = "#filterRoomsButtonText"
ROOMS_FILTER_BUTTON_SELECTOR = ".ctx-filters-rooms .button-dropdown-button"
ROOMS_FILTER_SELECT_ALL_SELECTOR = ".ctx-filters-rooms-dropdown .btnRoomsSelectAll"

RATES_FILTER_BUTTON_SELECTOR = ".ctx-filters-rates .button-dropdown-button"
RATES_FILTER_SELECT_NONE_SELECTOR = ".ctx-filters-rates-dropdown .btnHotelRatesSelectNone"
RATES_FILTER_BAR_LABEL = "Best Flexible Rate (BAR)"

_FETCH_EXPORT_SCRIPT = """
var start = arguments[0];
var end = arguments[1];
var callback = arguments[arguments.length - 1];
fetch(arguments[2], {
    method: 'POST',
    headers: {'Content-Type': 'application/x-www-form-urlencoded'},
    credentials: 'include',
    body: 'exportType=excel&start=' + start + '&end=' + end
}).then(function(res) {
    return res.blob().then(function(blob) {
        var reader = new FileReader();
        reader.onloadend = function() {
            callback({
                status: res.status,
                contentType: res.headers.get('Content-Type') || '',
                dataUrl: reader.result
            });
        };
        reader.onerror = function() { callback({error: 'FileReader failed'}); };
        reader.readAsDataURL(blob);
    });
}).catch(function(err) { callback({error: String(err)}); });
"""


def _fetch_export(driver, start_str, end_str, timeout=60, max_attempts=3):
    driver.set_script_timeout(timeout)
    # Same D-EDGE native alert wait_for_page_load retries around - if it fires
    # mid-export instead of mid-navigation, this is where it surfaces. Chrome's
    # default unhandledPromptBehavior already dismisses the alert itself as
    # part of raising the exception, so just retry regardless of whether
    # _dismiss_unexpected_alert finds anything left to accept.
    result = None
    last_err = None
    for _attempt in range(max_attempts):
        try:
            result = driver.execute_async_script(_FETCH_EXPORT_SCRIPT, start_str, end_str, EXPORT_URL)
            last_err = None
            break
        except UnexpectedAlertPresentException as e:
            last_err = e
            _dismiss_unexpected_alert(driver)
    if last_err is not None:
        raise last_err
    if result is None:
        # Seen in production: execute_async_script returning None instead of
        # raising, apparently when a native alert interrupts the script
        # mid-flight without surfacing as UnexpectedAlertPresentException.
        raise RuntimeError(
            "CM export script returned no result (likely interrupted by an "
            "unexpected D-EDGE dialog or page navigation)"
        )
    if result.get("error"):
        raise RuntimeError(f"CM export fetch failed: {result['error']}")
    if result.get("status") != 200:
        raise RuntimeError(f"CM export fetch returned HTTP {result.get('status')}")
    content_type = result.get("contentType", "")
    if "spreadsheetml" not in content_type:
        raise RuntimeError(
            f"Unexpected export response (expected an Excel file, got {content_type!r})"
        )
    # dataUrl looks like "data:<mime>;base64,<payload>".
    _, _, b64_payload = result["dataUrl"].partition(",")
    return base64.b64decode(b64_payload)


def _ensure_all_rooms_selected(driver, timeout=15):
    """The planning page's "Rooms to show" filter is a saved-per-account
    setting, not a one-off query param - the export endpoint (like the page
    itself) reads whatever was last saved via Planning/Monthly/SaveFilters,
    with no room-selection parameter of its own. Found by inspecting the
    extranet live: this account's filter had been narrowed to just Deluxe
    Room + Premiere Room, so every CM export silently carried only those two
    room types, and skip_unchanged's CM-vs-calculated diff could never match
    for the other 11 (no CM value to compare against at all).

    Click "All" in that filter before every export so a filter left narrowed
    by someone browsing the extranet by hand doesn't silently resurface.
    """
    try:
        text_el = WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, ROOMS_FILTER_TEXT_SELECTOR))
        )
    except Exception:
        _dump_login_diagnostics(driver, "no_rooms_filter")
        raise
    if text_el.text.strip().lower() == "all rooms":
        return

    log(driver, f"CM 'Rooms to show' filter was narrowed to {text_el.text.strip()!r} - selecting All before export")
    driver.find_element(By.CSS_SELECTOR, ROOMS_FILTER_BUTTON_SELECTOR).click()
    select_all = WebDriverWait(driver, timeout).until(
        EC.element_to_be_clickable((By.CSS_SELECTOR, ROOMS_FILTER_SELECT_ALL_SELECTOR))
    )
    select_all.click()
    # Clicking elsewhere commits the selection (fires SaveFilters) the same
    # way a human closing the dropdown would.
    driver.find_element(By.TAG_NAME, "body").click()

    WebDriverWait(driver, timeout).until(
        lambda d: d.find_element(By.CSS_SELECTOR, ROOMS_FILTER_TEXT_SELECTOR).text.strip().lower() == "all rooms"
    )


def _ensure_bar_rate_selected(driver, timeout=15):
    """The planning page's "Rates to show" filter is also a saved-per-account
    setting, same as _ensure_all_rooms_selected guards against for rooms - but
    here the fix isn't "select All". Found by inspecting the extranet live:
    the export's per-room "Left for sale" row only appears for whatever rate
    is currently selected, and this account has dozens of promotional/package
    rates (Indulgence, Black Friday, Staycation offers, ...) that aren't
    configured for every room type. The Anvaya Villa and The Anvaya Residence
    have no price under those narrower rates, so while one was selected they
    silently had no "Left for sale" row at all - missing from the export
    entirely, not just zeroed. Best Flexible Rate (BAR) is the one rate every
    room type always has, so force it to be the only selection before every
    export - not "All", which would also pull in every irrelevant promo rate.

    Unlike the rooms filter, this can't be checked from the button's display
    text: that text reads "N rate(s) from my hotel" for any single selection
    that isn't literally every rate (confirmed live - it showed "1 rate from
    my hotel" even while BAR alone was already selected), never the rate's
    name. So the dropdown has to be opened to read the actual checkbox state
    either way; there's no cheap short-circuit via the closed button text.
    """
    driver.find_element(By.CSS_SELECTOR, RATES_FILTER_BUTTON_SELECTOR).click()
    bar_checkbox = WebDriverWait(driver, timeout).until(
        EC.presence_of_element_located((
            By.XPATH,
            "(//label[contains(@class,'avp-label') and normalize-space(text())="
            f"'{RATES_FILTER_BAR_LABEL}']/ancestor::*[descendant::input[@type='checkbox']])[1]"
            "//input[@type='checkbox']"
        ))
    )
    other_checked = any(
        cb.is_selected() for cb in driver.find_elements(By.CSS_SELECTOR, ".ctx-filters-rates-dropdown input[type=checkbox]")
        if cb.get_attribute("id") != bar_checkbox.get_attribute("id")
    )
    if bar_checkbox.is_selected() and not other_checked:
        driver.find_element(By.TAG_NAME, "body").click()
        return

    log(driver, "CM 'Rates to show' filter wasn't set to exactly Best Flexible Rate (BAR) - fixing before export")
    WebDriverWait(driver, timeout).until(
        EC.element_to_be_clickable((By.CSS_SELECTOR, RATES_FILTER_SELECT_NONE_SELECTOR))
    ).click()
    if not bar_checkbox.is_selected():
        # The native checkbox is visually hidden behind a custom-styled span
        # (only that span is in the clickable render tree), so a normal
        # WebDriver click raises ElementNotInteractable even though the
        # input is present and toggling it is exactly what a real click on
        # its visible label would do.
        driver.execute_script("arguments[0].click();", bar_checkbox)
    WebDriverWait(driver, timeout).until(lambda d: bar_checkbox.is_selected())
    # Clicking elsewhere commits the selection (fires SaveFilters) the same
    # way a human closing the dropdown would.
    driver.find_element(By.TAG_NAME, "body").click()


def _open_planning(driver, username=None, password=None):
    """Load Planning/Monthly. It enforces session/device checks more strictly
    than ensure_logged_in's probe page (the pricing-grid "apply" screen), so
    re-check for both failure modes here:

    - the existing "/Device" bounce (same extranet.availpro.com domain,
      just needs the emailed device code - see _wait_for_device_authorization).
    - as of 2026-12-19, D-EDGE also started bouncing this page to a wholly
      separate SSO login at login.d-edge.com, demanding a fresh
      username/password login, even while ensure_logged_in's own
      extranet.availpro.com probe reports the session as valid. Found by
      inspecting a failed run's saved diagnostics (_dump_login_diagnostics):
      the page landed on login.d-edge.com with a plain login form, not the
      device-code page. _perform_login (shared with ensure_logged_in) handles
      that form generically, so just re-run it here and retry.
    """
    driver.get(PLANNING_URL)
    wait_for_page_load(driver)
    if "/Device" in driver.current_url:
        _wait_for_device_authorization(driver)
        driver.get(PLANNING_URL)
        wait_for_page_load(driver)

    if "extranet.availpro.com" not in driver.current_url:
        username = username or os.environ.get("DEDGE_USERNAME", "")
        password = password or os.environ.get("DEDGE_PASSWORD", "")
        log(driver, "Planning/Monthly bounced to a fresh D-EDGE login (session wasn't accepted here even "
                     "though it was on the pricing-grid page) - logging in again...")
        _perform_login(driver, username, password)
        if "/Device" in driver.current_url:
            _wait_for_device_authorization(driver)
        driver.get(PLANNING_URL)
        wait_for_page_load(driver)

    if "extranet.availpro.com" not in driver.current_url:
        raise RuntimeError(f"Still not on Planning/Monthly after re-login (at {driver.current_url})")
    _ensure_all_rooms_selected(driver)
    _ensure_bar_rate_selected(driver)


def verify_session(username=None, password=None, user_data_dir=DEFAULT_PROFILE_DIR):
    """Log in (if needed) and open the planning page, the same checks a
    pipeline run makes, without exporting or changing anything. If D-EDGE asks
    for a device code, this waits for it like a run would. Raises on failure."""
    username = username or os.environ.get("DEDGE_USERNAME", "")
    password = password or os.environ.get("DEDGE_PASSWORD", "")
    driver = setup_driver(user_data_dir)
    try:
        ensure_logged_in(driver, username, password)
        _open_planning(driver, username, password)
    finally:
        driver.quit()


def scrape_cm_inventory(driver=None, start_date=None, days=100, username=None, password=None,
                         user_data_dir=DEFAULT_PROFILE_DIR, headless=None):
    """Log into D-EDGE, export the Rooms planning grid as Excel, and process it.

    start_date: 'YYYY-MM-DD', defaults to today. days defaults to 100 to match
    the PMS scraper's range, so combine_inventory has full date overlap between
    the two sources.
    Credentials fall back to the DEDGE_USERNAME / DEDGE_PASSWORD env vars.
    """
    username = username or os.environ.get("DEDGE_USERNAME", "")
    password = password or os.environ.get("DEDGE_PASSWORD", "")

    from ...infrastructure.paths import get_data_dir
    data_dir = get_data_dir()
    os.makedirs(data_dir, exist_ok=True)

    owns_driver = driver is None
    try:
        if driver is None:
            driver = setup_driver(user_data_dir, headless=headless)

        ensure_logged_in(driver, username, password)

        # The export endpoint relies on server-side session state (current hotel /
        # planning context) that only gets set by actually loading the Planning
        # page, not just by having a valid extranet cookie.
        _open_planning(driver, username, password)

        start = datetime.strptime(start_date, "%Y-%m-%d") if start_date else datetime.now()
        end = start + timedelta(days=days)

        log(driver, f"Exporting CM planning from {start:%Y-%m-%d} to {end:%Y-%m-%d}...")
        content = _fetch_export(driver, start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))

        upload_path = os.path.join(data_dir, "cm_upload.xlsx")
        with open(upload_path, "wb") as f:
            f.write(content)
        log(driver, f"CM export saved to {upload_path}")

        result = process_cm_inventory()
        log(driver, result)
        return result

    finally:
        if owns_driver and driver and resolve_headless(headless):
            # Nobody can inspect a headless browser, and leaving it running keeps
            # the persistent profile locked for the next run.
            driver.quit()
        elif owns_driver and driver:
            # Leave the browser open for inspection, matching update_bar's habit.
            pass


if __name__ == "__main__":
    scrape_cm_inventory()
