# CS102 Lab 4: inventory report
# Fill in the five functions marked TODO. Do not change main().

import sys


def parse_line(line):
    parts = line.split()
    if len(parts) != 3:
        return None
    name, quantity, price = parts
    try:
        return name, int(quantity), float(price)
    except ValueError:
        return None


def total_value(items):
    total = 0.0
    for name, quantity, price in items:
        total += quantity * price
    return total


def most_valuable(items):
    best_name = None
    best_value = -1.0
    for name, quantity, price in items:
        value = quantity * price
        if value > best_value:
            best_value = value
            best_name = name
    return best_name


def low_stock(items, limit=5):
    result = []
    for name, quantity, price in items:
        if quantity < limit:
            result.append(name)
    return result


def by_value(items):
    return sorted(items, key=lambda item: (-item[1] * item[2], item[0]))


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
