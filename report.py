"""Generate an HTML report from the saved simulation results."""

import argparse
import csv
import json
from collections import Counter
from html import escape
from pathlib import Path
from statistics import mean
from urllib.parse import urlparse


ROOT = Path(__file__).parent
SCENARIOS = {"stable": "Стабильная сеть", "churn": "Динамические отказы",
             "mass_failure": "Массовый отказ"}
COLORS = {"Chord": "#275ec2", "ping-pong": "#bb542c"}
METRICS = {"hops": "Хопы", "latency_ms": "Задержка, мс", "messages": "Сообщения",
           "state": "Записи маршрутизации", "success_rate": "Успешные запросы, %",
           "maintenance": "Служебные сообщения на узел в секунду"}


def average(record, metric):
    value = record.get(metric)
    if isinstance(value, dict):
        return value["mean"]
    if metric == "success_rate" and value is not None:
        return 100 * value
    return value


def chart(series, metric, scenario):
    data = {a: [(s["start_s"], average(s, metric)) for s in series
                if s["scenario"] == scenario and s["algorithm"] == a and metric in s]
            for a in COLORS}
    upper = max(1, max((y for values in data.values() for _, y in values if y is not None), default=0))
    content = [f'<title>{escape(METRICS[metric])}</title>',
               '<path d="M56 13V139H505" stroke="#718094" fill="none"/>']
    for i in range(3):
        y = 139 - i * 58
        content.append(f'<text x="52" y="{y + 4}" text-anchor="end">{upper * i / 2:.3g}</text>')
        if i:
            content.append(f'<path d="M56 {y}H505" stroke="#dae2ed"/>')
    for seconds in range(0, 1801, 300):
        x = 56 + 449 * seconds / 1800
        content.append(f'<text x="{x:.2f}" y="157" text-anchor="middle">{seconds // 60}</text>')
    for algorithm, entries in data.items():
        points = " ".join(f"{56 + 449 * x / 1800:.2f},{139 - 116 * y / upper:.2f}"
                          for x, y in entries if y is not None)
        content.append(f'<polyline points="{points}" stroke="{COLORS[algorithm]}" stroke-width="2" fill="none"/>')
    return (f'<figure><figcaption>{escape(METRICS[metric])}</figcaption>'
            f'<svg viewBox="0 0 540 170" role="img">{"".join(content)}</svg></figure>')


def recovery(series, algorithm):
    rows = [s for s in series if s["scenario"] == "mass_failure" and s["algorithm"] == algorithm
            and "success_rate" in s]
    reference = mean(s["success_rate"] for s in rows if 750 <= s["start_s"] < 900)
    for row in rows:
        t = row["start_s"]
        if t >= 900 and row["success_rate"] >= 0.95 * reference:
            return f"{t - 900} с от начала окна (шаг измерения 30 с)"
    return "за время симуляции не наблюдалось"


def hop_histograms():
    counts = {(scenario, algorithm): Counter()
              for scenario in SCENARIOS for algorithm in COLORS}
    with (ROOT / "lookups.csv").open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            if row["success"] == "True":
                counts[row["scenario"], row["algorithm"]][int(row["hops"]) // 10] += 1

    plots = {}
    for scenario in SCENARIOS:
        figures = []
        for algorithm, color in COLORS.items():
            distribution = counts[scenario, algorithm]
            total = distribution.total()
            bins = max(distribution) + 1
            peak = max(distribution.values()) / total * 100
            width = 446 / bins
            bars = "".join(
                f'<rect x="{56 + bucket * width:.2f}" y="{137 - 114 * count / total * 100 / peak:.2f}" '
                f'width="{width * 0.9:.2f}" height="{114 * count / total * 100 / peak:.2f}" fill="{color}"/>'
                for bucket, count in sorted(distribution.items())
            )
            labels = "".join(
                f'<text x="{56 + 446 * part / 4:.2f}" y="154" text-anchor="middle">{bins * 10 * part // 4}</text>'
                for part in range(5)
            )
            figures.append(
                f'<figure><figcaption>{algorithm}, {total:,} успешных запросов</figcaption>'
                '<svg viewBox="0 0 540 175" role="img"><title>Гистограмма числа хопов</title>'
                '<path d="M56 23V137H503" stroke="#718094" fill="none"/>'
                f'<text x="52" y="27" text-anchor="end">{peak:.1f}%</text>'
                f'<text x="52" y="140" text-anchor="end">0%</text>{bars}{labels}'
                '<text x="280" y="170" text-anchor="middle">Число хопов</text></svg></figure>'
            )
        plots[scenario] = '<div class="charts">' + "".join(figures) + "</div>"
    return plots


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", help="HTTPS-адрес учебного репозитория")
    args = parser.parse_args()
    if args.repository:
        parsed = urlparse(args.repository)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            parser.error("Нужен HTTPS-адрес учебного репозитория без учётных данных.")
        address = escape(args.repository, quote=True)
        repository = f'<a href="{address}">{address}</a>'
    else:
        repository = "Ссылка ожидается"

    summaries = json.loads((ROOT / "summary.json").read_text())
    series = json.loads((ROOT / "series.json").read_text())
    with (ROOT / "maintenance.csv").open() as file:
        for record in csv.DictReader(file):
            for algorithm, key in (("Chord", "chord_messages"), ("ping-pong", "ping_pong_messages")):
                series.append(dict(scenario=record["scenario"], algorithm=algorithm,
                                   start_s=int(record["time_s"]),
                                   maintenance=int(record[key]) / (30 * int(record["nodes"]))))

    headers = "".join(f"<th>{escape(title)}</th>" for title in METRICS.values())
    rows = []
    for item in summaries:
        cells = []
        for metric in METRICS:
            if metric == "maintenance":
                value = f"{item['maintenance_messages_per_node_second']:.3f}"
            elif metric == "success_rate":
                value = f"{average(item, metric):.2f}"
            else:
                value = f"{item[metric]['mean']:.2f} ± {item[metric]['std']:.2f}"
            cells.append(f"<td>{value}</td>")
        rows.append(f"<tr><td>{SCENARIOS[item['scenario']]}</td><td>{item['algorithm']}</td>{''.join(cells)}</tr>")

    distributions = hop_histograms()
    charts = "".join(f'<h3>{SCENARIOS[scenario]}</h3><div class="charts">'
                     + "".join(chart(series, metric, scenario) for metric in METRICS) + "</div>"
                     + f'<h4>Распределение числа хопов</h4>{distributions[scenario]}'
                     for scenario in SCENARIOS)
    html = f"""<!doctype html>
<html lang="ru"><meta charset="utf-8"><title>ЛР2. Распределённый поиск — вариант 31</title>
<style>
body{{max-width:1070px;margin:3rem auto;padding:0 2rem;font:16px/1.53 system-ui;color:#162338;background:#fff}}
h1{{line-height:1.13}} table{{border-collapse:collapse;font-size:.81rem;width:100%}}
th,td{{border:1px solid #ccd7e4;padding:.48rem;text-align:right}} th{{background:#edf3fa}}
th:nth-child(-n+2),td:nth-child(-n+2){{text-align:left}}
.charts{{display:grid;grid-template-columns:repeat(auto-fit,minmax(335px,1fr));gap:.5rem}}
figure{{margin:0;border:1px solid #dfe6ef;padding:.4rem;break-inside:avoid}}
figcaption{{font-weight:600}} svg{{width:100%;font-size:11px;fill:#41526a}}
@media print{{body{{margin:0;padding:0}}.charts{{grid-template-columns:1fr 1fr}}}}
</style>
<h1>ЛР2. Распределённый поиск</h1>
<p>НИТУ МИСИС · Облачные технологии / Глобальные сети<br>
Вариант 31<br>
Chord, 1000 узлов, 4% отказов, 19 950 запросов на сценарий.</p>
<p>Репозиторий проекта — {repository}.</p>
<p>Локальные материалы для воспроизведения: <a href="simulate.py">симулятор</a>,
<a href="config.json">конфигурация</a>, <a href="lookups.csv">запросы</a>,
<a href="maintenance.csv">служебный трафик</a>.</p>
<h2>Цель и методика</h2>
<p>Сравнить Chord с последовательным опросом ping-pong при стабильной работе и отказах.
Физическая топология — связный неориентированный граф из 1000 узлов. Кольцевые рёбра обеспечивают
связность, дополнительные рёбра созданы с фиксированным seed 311216. Модель задержки одного
логического сообщения равна 3 мс плюс 2 мс на ребро кратчайшего физического пути. Отказ узла
моделирует остановку процесса DHT, физические каналы под ним остаются доступными.</p>
<p>В каждом сценарии выполняются 19 950 поисков со случайными источниками и 20-битными ключами за
1800 симулированных секунд. В одном сценарии оба алгоритма получают один поток. Chord хранит
преемника и уникальные ссылки finger table, пересылает запрос к ближайшему предшественнику ключа
в таблице и возвращает один ответ в источник. В ping-pong запрос последовательно проверяет узлы
через преемников, с ответом на каждую проверку. При тайм-ауте 30 с поиск считается неуспешным.
Отдельный валидатор проверяет найденный ответ по текущему владельцу ключа.</p>
<p>Сценарии: стабильная сеть, ротация четырёх групп по 10 узлов каждые 120 с и одновременный отказ
40 узлов на отметке 900 с с возвращением через 120 с. Снимок для стабилизации обновляется каждые
30 с. Модель учитывает служебные сообщения, но применяет новую топологию синхронно.
Служебный трафик учитывается как два сообщения на зондирование преемника, плюс два сообщения
на зондирование предшественника и по два сообщения на уникальную ссылку Chord. Это оценка числа
зондов, без моделирования сетевых очередей, репликации, потерь пакетов и асинхронных гонок.</p>
<h2>Результаты</h2>
<p>Значения «среднее ± стандартное отклонение» рассчитаны по успешным запросам. Доля успеха
учитывает все запросы. Служебный трафик приведён за секунду на активный узел.</p>
<table><thead><tr><th>Сценарий</th><th>Алгоритм</th>{headers}</tr></thead>
<tbody>{''.join(rows)}</tbody></table>
<p>После массового отказа успешность достигла 95% от предаварийной доли для Chord через
{recovery(series, "Chord")}, для ping-pong — через {recovery(series, "ping-pong")}.</p>
<p>На графиках горизонтальная ось показывает минуты моделирования, шаг агрегации 30 с.
<span style="color:#275ec2">Синий — Chord.</span> <span style="color:#bb542c">Терракотовый — ping-pong.</span></p>
<p>Гистограммы учитывают только успешные запросы. Ширина интервала — 10 хопов.
Шкалы позволяют рассмотреть распределение отдельно для каждого алгоритма.</p>
{charts}
<h2>Обсуждение и выводы</h2>
<p>В стабильном режиме таблица пальцев сокращает длину пути и число сообщений по сравнению
с последовательным перебором. Служебная цена Chord выше, потому что обслуживаются дополнительные
маршруты. Старые ссылки и изменившиеся интервалы ответственности объясняют провалы между отказом
и стабилизацией. Измеренное восстановление отражает интервал обновления и размер окна наблюдения.
Результаты модели сравнивают алгоритмы в заданных сценариях и зависят от выбранной политики
стабилизации и отсутствия повторных попыток.</p>
<p>Воспроизведение: <code>python3 simulate.py</code>, затем <code>python3 report.py</code>.</p>
</html>
"""
    (ROOT / "report.html").write_text(html, encoding="utf-8")


if __name__ == "__main__":
    main()
