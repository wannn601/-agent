import argparse
import csv
import os

REGIONS = {
    "华东": 30000,
    "华南": 25000,
    "华北": 20000,
    "西部": 12000,
}
GROWTH_2025 = {
    "华东": 4000,
    "华南": 0,
    "华北": 0,
    "西部": 0,
}
PRODUCTS = [("产品A", 0.5), ("产品B", 0.3), ("产品C", 0.2)]
RETURN_RATE = {
    "华东": 0.04,
    "华北": 0.05,
    "西部": 0.03,
}


def return_rate(region, year, month):
    if region == "华南":
        if year == 2025 and month in (4, 5, 6):
            return 0.12
        if year == 2025:
            return 0.06
        return 0.05
    return RETURN_RATE[region]


def build_rows():
    rows = []
    for year in (2024, 2025):
        for month in range(1, 13):
            for region, base in REGIONS.items():
                current = base
                if year == 2025:
                    current += GROWTH_2025[region]
                if year == 2025 and region == "华南" and month in (4, 5, 6):
                    current = current * 0.6
                for product, share in PRODUCTS:
                    sales = round(current * share, 2)
                    orders = int(round(sales / 100))
                    returns = int(round(orders * return_rate(region, year, month)))
                    rows.append([
                        "%d-%02d" % (year, month),
                        region,
                        product,
                        "%.2f" % sales,
                        str(orders),
                        str(returns),
                    ])
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "sales_sample.csv"))
    args = parser.parse_args()

    rows = build_rows()
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["月份", "区域", "产品", "销售额", "订单数", "退货数"])
        writer.writerows(rows)

    total_by_year = {}
    total_by_region_2025 = {}
    for row in rows:
        year = row[0][:4]
        value = float(row[3])
        total_by_year[year] = total_by_year.get(year, 0) + value
        if year == "2025":
            total_by_region_2025[row[1]] = total_by_region_2025.get(row[1], 0) + value

    print("已生成 %s，共 %d 行" % (args.out, len(rows)))
    print("2024 年总销售额：%.0f" % total_by_year["2024"])
    print("2025 年总销售额：%.0f" % total_by_year["2025"])
    for region in ("华东", "华南", "华北", "西部"):
        print("2025 年%s销售额：%.0f" % (region, total_by_region_2025[region]))


if __name__ == "__main__":
    main()
