"""Render local evaluation receipts as a static, sanitized dashboard."""
from argparse import ArgumentParser
import html
import json
from pathlib import Path


def render(report):
    def value(item):
        return html.escape('Unavailable' if item is None else str(item))

    if 'cells' in report:
        status = 'Planned wave. No live measurements in this receipt.'
        arms = sorted({row['arm'] for row in report['cells']})
        rows = [(arm, 'Planned', *(None,) * 10) for arm in arms]
    else:
        status = 'Official grade and first-attempt inference metrics for the paired wave.'
        rows = [(arm, f"{row['resolved']}/{row['denominator']}", row['p50_ms'], row['p95_ms'],
                 row['token_usage']['input_tokens'], row['token_usage']['output_tokens'],
                 row.get('estimated_cost_usd'), row['cost_per_resolved_usd'], row.get('model_calls_observed'),
                 row['tool_calls_observed'], json.dumps(row['outcomes'], sort_keys=True) if 'outcomes' in row else None,
                 json.dumps(row['failures'], sort_keys=True))
                for arm, row in sorted(report.items())]
    headers = ('Arm', 'Resolved', 'P50 ms', 'P95 ms', 'Input tokens', 'Output tokens',
               'Estimated USD', 'USD per resolved', 'Model calls', 'Tool calls', 'Outcomes', 'Failure classes')
    head = ''.join(f'<th scope="col">{value(cell)}</th>' for cell in headers)
    table = ''.join('<tr>'+''.join(f'<td>{value(cell)}</td>' for cell in row)+'</tr>' for row in rows)
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><title>Agent evaluation</title>'
            '<style>body{font:16px system-ui;margin:2rem;color:#14213d}table{border-collapse:collapse}'
            'td,th{padding:.65rem;border-bottom:1px solid #ddd;text-align:left}'
            'th{background:#edf4fb}</style><main><h1>Agent evaluation</h1>'
            f'<p>{value(status)}</p><table><thead><tr>{head}</tr></thead><tbody>{table}</tbody></table></main></html>')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.write_text(render(json.loads(args.report.read_text(encoding='utf8'))), encoding='utf8')


if __name__ == '__main__':
    main()
