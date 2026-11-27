import datetime
from collections import defaultdict

def aggregate_prices_to_hours(raw_prices):
    """
    Aggregate 15-minute interval prices to hourly averages.
    Returns a dict mapping hour (0-23) to average price for that hour.
    """
    if not raw_prices or len(raw_prices) == 0:
        return {}

    hourly_prices = defaultdict(list)

    for entry in raw_prices:
        if entry is None:
            continue
        # raw_today/raw_tomorrow entries have 'start', 'end', 'value'
        start = entry.get("start")
        value = entry.get("value")

        if start is None or value is None:
            continue

        # Parse the start time to get the hour
        if isinstance(start, str):
            # Parse ISO format datetime string
            try:
                dt = datetime.datetime.fromisoformat(start.replace("Z", "+00:00"))
                hour = dt.hour
            except ValueError:
                continue
        elif hasattr(start, 'hour'):
            # Already a datetime object
            hour = start.hour
        else:
            continue

        hourly_prices[hour].append(value)

    # Calculate average price for each hour
    return {hour: sum(prices) / len(prices) for hour, prices in hourly_prices.items() if prices}


def get_hourly_prices_list(raw_prices):
    """
    Convert raw prices (possibly 15-min intervals) to a list of 24 hourly prices.
    Returns list where index 0 = hour 0, index 23 = hour 23.
    """
    hourly_avg = aggregate_prices_to_hours(raw_prices)
    if not hourly_avg:
        return []

    # Create list of 24 prices, None for missing hours
    return [hourly_avg.get(h) for h in range(24)]


@time_trigger("startup", "cron(*/2 * * * *)")
def update_saving_hours():
    now = datetime.datetime.now()
    current_hour = now.hour

    log.info("Running power saving script at %s" % now)

    nordpool_sensor = sensor.nordpool
    attrs = state.getattr(nordpool_sensor)

    # Try to use raw_today which has timestamps (works with 15-min or hourly intervals)
    raw_today = attrs.get("raw_today", [])
    raw_tomorrow = attrs.get("raw_tomorrow", [])

    # Get hourly prices (aggregated from 15-min intervals if needed)
    if raw_today and len(raw_today) > 0:
        today_prices = get_hourly_prices_list(raw_today)
    else:
        # Fallback to 'today' attribute (legacy hourly format)
        today_prices = attrs.get("today", [])

    if not today_prices or len(today_prices) == 0:
        log.warning("No price data available for today")
        return

    # Filter out None values for sorting, but keep track of original indices
    valid_hour_prices = [(hour, price) for hour, price in enumerate(today_prices) if price is not None]

    if not valid_hour_prices:
        log.warning("No valid prices available for today")
        return

    # Sort by price to rank hours
    hour_price_pairs = sorted(valid_hour_prices, key=lambda v: v[1])
    num_valid_hours = len(hour_price_pairs)

    # Create a lookup table from hour to index. Index of 0 is the least expensive hour.
    most_expensive_today = {}
    for i, (hour, price) in enumerate(hour_price_pairs):
        most_expensive_today[hour] = i

    # Try to fetch tomorrow's prices
    if raw_tomorrow and len(raw_tomorrow) > 0:
        tomorrow_prices = get_hourly_prices_list(raw_tomorrow)
    else:
        # Fallback to 'tomorrow' attribute (legacy hourly format)
        tomorrow_prices = attrs.get("tomorrow", [])

    most_expensive_tomorrow = {}
    num_valid_hours_tomorrow = 0

    # If prices for tomorrow are available
    if tomorrow_prices and len(tomorrow_prices) > 0 and tomorrow_prices[0] is not None:
        valid_hour_prices_tomorrow = [(hour, price) for hour, price in enumerate(tomorrow_prices) if price is not None]

        if valid_hour_prices_tomorrow:
            hour_price_pairs_tomorrow = sorted(valid_hour_prices_tomorrow, key=lambda v: v[1])
            num_valid_hours_tomorrow = len(hour_price_pairs_tomorrow)

            for i, (hour, price) in enumerate(hour_price_pairs_tomorrow):
                most_expensive_tomorrow[hour] = i

    # Generate 23 sensors for least and most expensive hours of the day
    for i in range(1, 24):
        # Generate schedule attribute for today
        least_n_expensive = []
        for v in range(24):
            if v in most_expensive_today:
                least_n_expensive.append({
                    "price": today_prices[v],
                    "hour": v,
                    "state": most_expensive_today[v] < i
                })
            else:
                least_n_expensive.append({
                    "price": None,
                    "hour": v,
                    "state": False
                })

        # If tomorrow's prices are available, generate schedule for tomorrow
        if num_valid_hours_tomorrow > 0:
            least_n_expensive_tomorrow = []
            for v in range(24):
                if v in most_expensive_tomorrow:
                    least_n_expensive_tomorrow.append({
                        "price": tomorrow_prices[v],
                        "hour": v,
                        "state": most_expensive_tomorrow[v] < i
                    })
                else:
                    least_n_expensive_tomorrow.append({
                        "price": None,
                        "hour": v,
                        "state": False
                    })
        else:
            least_n_expensive_tomorrow = []

        # Determine current state - is current hour among the i least expensive?
        current_is_least_expensive = current_hour in most_expensive_today and most_expensive_today[current_hour] < i

        # Set the new state of the sensor
        state.set(
            "sensor.powersaving_%s_least_expensive" % i,
            current_is_least_expensive,
            new_attributes={
                "today_prices": today_prices,
                "today": least_n_expensive,
                "tomorrow_prices": tomorrow_prices,
                "tomorrow": least_n_expensive_tomorrow
            }
        )

        # Generate schedule for most expensive hours today
        n_most_expensive = []
        for v in range(24):
            if v in most_expensive_today:
                n_most_expensive.append({v: most_expensive_today[v] >= num_valid_hours - i})
            else:
                n_most_expensive.append({v: False})

        # If tomorrow's prices are available, generate schedule for tomorrow
        if num_valid_hours_tomorrow > 0:
            n_most_expensive_tomorrow = []
            for v in range(24):
                if v in most_expensive_tomorrow:
                    n_most_expensive_tomorrow.append({v: most_expensive_tomorrow[v] >= num_valid_hours_tomorrow - i})
                else:
                    n_most_expensive_tomorrow.append({v: False})
        else:
            n_most_expensive_tomorrow = []

        # Determine current state - is current hour among the i most expensive?
        current_is_most_expensive = current_hour in most_expensive_today and most_expensive_today[current_hour] >= num_valid_hours - i

        # Set the new state of the sensor
        state.set(
            "sensor.powersaving_%s_most_expensive" % i,
            current_is_most_expensive,
            new_attributes={
                "today_prices": today_prices,
                "today": n_most_expensive,
                "tomorrow_prices": tomorrow_prices,
                "tomorrow": n_most_expensive_tomorrow
            }
        )
