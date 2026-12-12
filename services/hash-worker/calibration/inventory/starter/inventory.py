# CS102 Lab 4: inventory report
# Fill in the five functions marked TODO. Do not change main().

import sys


def parse_line(line):
    """TODO: turn 'name quantity price' into (name, int quantity, float price).

    Return None for a line that is not like that.
    """
    raise NotImplementedError


def total_value(items):
    """TODO: the value of all the stock: the sum of quantity * price."""
    raise NotImplementedError


def most_valuable(items):
    """TODO: the name of the item whose stock is worth the most (None if no items)."""
    raise NotImplementedError


def low_stock(items, limit=5):
    """TODO: names of the items with fewer than `limit` units, in input order."""
    raise NotImplementedError


def by_value(items):
    """TODO: the items, most valuable stock first; equal values by name."""
    raise NotImplementedError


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
