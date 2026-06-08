"""Author the 30 golden eval tasks WITH ground truth computed from the database.

The key design choice for a trustworthy eval: every `expected_answer_key_facts` entry is computed
by running real SQL against data/kauri.duckdb here, not hand-guessed. Re-run this whenever the
synthetic DB is regenerated so the ground truth stays correct.

Run:  python evals/author_golden_tasks.py   ->   evals/golden_tasks.jsonl
"""
from __future__ import annotations

import json
import os

import duckdb

DB = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "kauri.duckdb"))
OUT = os.path.join(os.path.dirname(__file__), "golden_tasks.jsonl")
con = duckdb.connect(DB, read_only=True)


def scalar(sql: str):
    return con.execute(sql).fetchone()[0]


def names(sql: str) -> str:
    return "; ".join(r[0] for r in con.execute(sql).fetchall())


def money(v) -> str:
    return f"NZ${float(v):,.0f}"


def pct(v) -> str:
    return f"{float(v) * 100:.1f}%"


def intf(v) -> str:
    return f"{int(v):,}"


Y25 = "EXTRACT(year FROM o.order_date) = 2025 AND o.status <> 'cancelled'"
J = "FROM order_lines ol JOIN orders o ON o.order_id = ol.order_id"

TASKS = []


def add(tid, difficulty, question, key_facts, tables):
    TASKS.append({"id": tid, "difficulty": difficulty, "question": question,
                  "expected_answer_key_facts": key_facts, "expected_table_touched": tables})


# ----------------------------------------------------------------- EASY (10)
add("E01", "easy", "How many customers are there in total?",
    [f"There are {intf(scalar('SELECT COUNT(*) FROM customers'))} customers."], ["customers"])

add("E02", "easy", "How many products are currently active?",
    [f"There are {intf(scalar('SELECT COUNT(*) FROM products WHERE active'))} active products."], ["products"])

n_cancelled = scalar("SELECT COUNT(*) FROM orders WHERE status='cancelled'")
add("E03", "easy", "How many orders have a status of 'cancelled'?",
    [f"{intf(n_cancelled)} orders are cancelled."], ["orders"])

add("E04", "easy", "How many distinct product categories are there?",
    [f"There are {intf(scalar('SELECT COUNT(DISTINCT category) FROM products'))} distinct product categories."], ["products"])

add("E05", "easy", "How many distinct warehouses appear in inventory movements?",
    [f"There are {intf(scalar('SELECT COUNT(DISTINCT warehouse) FROM inventory_movements'))} distinct warehouses."], ["inventory_movements"])

add("E06", "easy", "What is the average customer credit limit?",
    [f"The average credit limit is about {money(scalar('SELECT AVG(credit_limit) FROM customers'))}."], ["customers"])

add("E07", "easy", "How many orders were placed in 2025?",
    [f"{intf(scalar('SELECT COUNT(*) FROM orders WHERE EXTRACT(year FROM order_date)=2025'))} orders were placed in 2025."], ["orders"])

n_complete = scalar("SELECT COUNT(*) FROM production_runs WHERE status='complete'")
add("E08", "easy", "How many production runs have status 'complete'?",
    [f"{intf(n_complete)} production runs are complete."], ["production_runs"])

add("E09", "easy", "What is the total quantity across all order lines?",
    [f"The total order-line quantity is {intf(scalar('SELECT SUM(quantity) FROM order_lines'))}."], ["order_lines"])

add("E10", "easy", "What are the distinct customer segments?",
    ["The segments are Government, OEM, Retail, and Wholesale.",
     f"There are {intf(scalar('SELECT COUNT(DISTINCT segment) FROM customers'))} segments."], ["customers"])

# --------------------------------------------------------------- MEDIUM (10)
rev_2025 = scalar(f"SELECT SUM(ol.line_amount) {J} WHERE {Y25}")
add("M01", "medium", "What was the total revenue (sum of order line amounts) in 2025, excluding cancelled orders?",
    [f"Total 2025 revenue (excl. cancelled) is about {money(rev_2025)}."], ["order_lines", "orders"])

top5_cust = names(f"SELECT c.customer_name {J} JOIN customers c ON c.customer_id=o.customer_id "
                  f"WHERE {Y25} GROUP BY c.customer_id,c.customer_name ORDER BY SUM(ol.line_amount) DESC LIMIT 5")
add("M02", "medium", "Who were the top 5 customers by total revenue in 2025 (excluding cancelled orders)?",
    [f"The top 5 customers are: {top5_cust}."], ["order_lines", "orders", "customers"])

online_rev = scalar(f"SELECT SUM(ol.line_amount) {J} WHERE {Y25} AND o.channel='online'")
add("M03", "medium", "What was the total revenue from the 'online' channel in 2025 (excluding cancelled orders)?",
    [f"Online-channel 2025 revenue is about {money(online_rev)}."], ["order_lines", "orders"])

top5_prod = names(f"SELECT p.product_name {J} JOIN products p ON p.product_id=ol.product_id "
                  f"WHERE {Y25} GROUP BY p.product_id,p.product_name ORDER BY SUM(ol.line_amount) DESC LIMIT 5")
add("M04", "medium", "What were the top 5 products by revenue in 2025 (excluding cancelled orders)?",
    [f"The top 5 products are: {top5_prod}."], ["order_lines", "orders", "products"])

aov = scalar(f"SELECT SUM(ol.line_amount)/COUNT(DISTINCT o.order_id) {J} WHERE {Y25}")
add("M05", "medium", "What was the average order value (total line amount divided by number of orders) in 2025, excluding cancelled orders?",
    [f"The average 2025 order value is about {money(aov)}."], ["order_lines", "orders"])

n_invoiced = scalar("SELECT COUNT(*) FROM orders WHERE status='invoiced' AND EXTRACT(year FROM order_date)=2025")
add("M06", "medium", "How many orders had status 'invoiced' in 2025?",
    [f"{intf(n_invoiced)} orders were invoiced in 2025."], ["orders"])

top_cat = names(f"SELECT p.category {J} JOIN products p ON p.product_id=ol.product_id "
                f"WHERE {Y25} GROUP BY p.category ORDER BY SUM(ol.line_amount) DESC LIMIT 1")
add("M07", "medium", "Which product category generated the most revenue in 2025 (excluding cancelled orders)?",
    [f"The top category is {top_cat}."], ["order_lines", "orders", "products"])

margin_2025 = scalar(f"SELECT SUM(ol.line_amount - ol.quantity*p.unit_cost) {J} "
                     f"JOIN products p ON p.product_id=ol.product_id WHERE {Y25}")
add("M08", "medium", "What was the total gross margin (revenue minus quantity times unit cost) in 2025, excluding cancelled orders?",
    [f"Total 2025 gross margin is about {money(margin_2025)}."], ["order_lines", "orders", "products"])

wholesale_rev = scalar(f"SELECT SUM(ol.line_amount) {J} JOIN customers c ON c.customer_id=o.customer_id "
                       f"WHERE {Y25} AND c.segment='Wholesale'")
add("M09", "medium", "What was the total 2025 revenue from customers in the 'Wholesale' segment (excluding cancelled orders)?",
    [f"Wholesale-segment 2025 revenue is about {money(wholesale_rev)}."], ["order_lines", "orders", "customers"])

n_distributor = scalar("SELECT COUNT(*) FROM orders WHERE channel='distributor'")
add("M10", "medium", "How many orders were placed through the 'distributor' channel (all time)?",
    [f"{intf(n_distributor)} orders used the distributor channel."], ["orders"])

# ----------------------------------------------------------------- HARD (10)
scrap_rate = scalar("SELECT SUM(scrap_qty)*1.0/SUM(actual_qty) FROM production_runs WHERE status='complete'")
add("H01", "hard", "What is the overall average scrap rate (total scrap quantity divided by total actual quantity) for completed production runs?",
    [f"The overall scrap rate for completed runs is about {pct(scrap_rate)}."], ["production_runs"])

worst_scrap_cat = names("SELECT p.category FROM production_runs r JOIN products p ON p.product_id=r.product_id "
                        "WHERE r.status='complete' AND r.actual_qty>0 GROUP BY p.category "
                        "ORDER BY AVG(r.scrap_qty*1.0/r.actual_qty) DESC LIMIT 1")
add("H02", "hard", "Which product category has the highest average scrap rate among completed production runs?",
    [f"The category with the highest average scrap rate is {worst_scrap_cat}."], ["production_runs", "products"])

n_issue_gt_recv = scalar(
    "SELECT COUNT(*) FROM (SELECT product_id, "
    "SUM(CASE WHEN movement_type='issue' THEN -quantity ELSE 0 END) iss, "
    "SUM(CASE WHEN movement_type='receipt' THEN quantity ELSE 0 END) rec "
    "FROM inventory_movements GROUP BY product_id) t WHERE iss > rec")
add("H03", "hard", "How many products have a total issued inventory quantity that exceeds their total received quantity?",
    [f"{intf(n_issue_gt_recv)} products have issued quantity exceeding received quantity."], ["inventory_movements"])

top5_margin = names(f"SELECT c.customer_name {J} JOIN products p ON p.product_id=ol.product_id "
                    f"JOIN customers c ON c.customer_id=o.customer_id WHERE {Y25} "
                    f"GROUP BY c.customer_id,c.customer_name "
                    f"ORDER BY SUM(ol.line_amount - ol.quantity*p.unit_cost) DESC LIMIT 5")
add("H04", "hard", "Who were the top 5 customers by total gross margin in 2025 (excluding cancelled orders)?",
    [f"The top 5 customers by gross margin are: {top5_margin}."], ["order_lines", "orders", "products", "customers"])

q3_rev = scalar(f"SELECT SUM(ol.line_amount) {J} WHERE {Y25} AND EXTRACT(month FROM o.order_date) BETWEEN 7 AND 9")
add("H05", "hard", "What was the total revenue in Q3 2025 (July to September), excluding cancelled orders?",
    [f"Q3 2025 revenue is about {money(q3_rev)}."], ["order_lines", "orders"])

avg_disc = scalar(f"SELECT AVG(ol.discount_pct) {J} WHERE {Y25}")
add("H06", "hard", "What was the average line-item discount percentage across all 2025 order lines (excluding cancelled orders)?",
    [f"The average 2025 line discount is about {pct(avg_disc)}."], ["order_lines", "orders"])

net_output = scalar("SELECT SUM(actual_qty - scrap_qty) FROM production_runs WHERE status='complete'")
add("H07", "hard", "What is the total net good output (actual quantity minus scrap quantity) across all completed production runs?",
    [f"Total net good output for completed runs is {intf(net_output)} units."], ["production_runs"])

attainment = scalar("SELECT AVG(actual_qty*1.0/planned_qty) FROM production_runs WHERE status='complete' AND planned_qty>0")
add("H08", "hard", "On average, what fraction of planned quantity did completed production runs actually produce (actual divided by planned)?",
    [f"Completed runs produced on average about {pct(attainment)} of planned quantity."], ["production_runs"])

margin_pct = scalar(f"SELECT SUM(ol.line_amount - ol.quantity*p.unit_cost)/SUM(ol.line_amount) {J} "
                    f"JOIN products p ON p.product_id=ol.product_id WHERE {Y25}")
add("H09", "hard", "What was the overall gross margin percentage (gross margin divided by revenue) in 2025, excluding cancelled orders?",
    [f"The 2025 gross margin percentage is about {pct(margin_pct)}."], ["order_lines", "orders", "products"])

top1 = con.execute(f"SELECT c.customer_name, SUM(ol.line_amount) {J} JOIN customers c ON c.customer_id=o.customer_id "
                   f"WHERE {Y25} GROUP BY c.customer_id,c.customer_name ORDER BY 2 DESC LIMIT 1").fetchone()
add("H10", "hard", "Who was the single highest-revenue customer in 2025 (excluding cancelled orders), and roughly how much revenue did they generate?",
    [f"The top customer was {top1[0]}.", f"They generated about {money(top1[1])} in 2025 revenue."],
    ["order_lines", "orders", "customers"])


def main():
    with open(OUT, "w", encoding="utf-8") as f:
        for t in TASKS:
            f.write(json.dumps(t, ensure_ascii=False) + "\n")
    by_diff = {}
    for t in TASKS:
        by_diff[t["difficulty"]] = by_diff.get(t["difficulty"], 0) + 1
    print(f"Wrote {len(TASKS)} tasks to {OUT}")
    print("By difficulty:", by_diff)


if __name__ == "__main__":
    main()
