# CS102 Lab 4: inventory report
# Fill in the five functions marked TODO. Do not change main().

import sys


def parse_line(line):
    """Split a line into its three fields."""
    tokens = line.split()
    # every line needs a name, an amount and a cost
    if len(tokens) != 3:
        return None
    label, amount, cost = tokens
    try:
        return label, int(amount), float(cost)
    except ValueError:
        # not numbers
        return None


def total_value(items):
    """Add up what everything is worth."""
    worth = 0.0
    for label, amount, cost in items:
        worth += amount * cost
    return worth


def most_valuable(items):
    top_label = None
    top_worth = -1.0
    for label, amount, cost in items:
        worth = amount * cost   # value of this line
        if worth > top_worth:
            top_worth = worth
            top_label = label
    return top_label


def low_stock(items, limit=5):
    """Items that need reordering."""
    reorder = []
    for label, amount, cost in items:
        if amount < limit:
            reorder.append(label)
    return reorder


def by_value(items):
    # most valuable first, then alphabetical
    return sorted(items, key=lambda entry: (-entry[1] * entry[2], entry[0]))


def main():
    items = []
    for line in sys.stdin:
        item = parse_line(line)
        if item is None:
            print(f"skipping: {line.strip()}", file=sys.stderr)
            continue
        items.append(item)
    if not items:
        print("no items")
        return
    print(f"total value: {total_value(items):.2f}")
    print(f"most valuable: {most_valuable(items)}")
    print("low stock:", ", ".join(low_stock(items)) or "none")
    for name, quantity, price in by_value(items):
        print(f"{name:<12}{quantity:>6}{quantity * price:>12.2f}")


if __name__ == "__main__":
    main()
