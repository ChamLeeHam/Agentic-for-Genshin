"""Developer CLI: validate cases or replay the real Agent with offline transports."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from genshin_assistant.ai.evaluation.cases import case_schema, load_case_document


def main(argv=None):
    parser = argparse.ArgumentParser(description='离线校验或回放 AI 案例，不访问真实模型、搜索或群消息。')
    commands = parser.add_subparsers(dest='command', required=True)
    validate = commands.add_parser('validate', help='校验 JSON 或 JSONL 案例')
    validate.add_argument('paths', nargs='+', type=Path)
    validate.add_argument('--check-files', action='store_true', help='检查图片夹具是否位于案例目录且存在')
    validate.add_argument('--json', action='store_true', help='输出结构化校验报告')
    schema = commands.add_parser('schema', help='输出当前版本的 JSON Schema')
    schema.add_argument('--output', type=Path)
    replay = commands.add_parser('replay', help='用固定返回回放实际 Agent 调用链')
    replay.add_argument('paths', nargs='+', type=Path)
    replay.add_argument('--case', dest='case_ids', action='append', help='指定案例编号，可重复')
    replay.add_argument('--retry-failed', type=Path, help='重跑旧报告中的异常、兜底或夹具缺失案例')
    replay.add_argument('--output', required=True, type=Path)
    replay.add_argument('--work-dir', required=True, type=Path, help='独立临时目录，不使用日常软件数据')
    replay.add_argument('--single-agent', action='store_true', help='回放单 Agent 模式；默认多阶段流水线')
    check = commands.add_parser('check', help='执行行为检查并保留人工复核项')
    check.add_argument('paths', nargs='+', type=Path)
    check.add_argument('--report', required=True, type=Path)
    check.add_argument('--output', required=True, type=Path)
    check.add_argument('--reviews', type=Path)
    check.add_argument('--review-template', type=Path)
    freeze = commands.add_parser('baseline', help='冻结回放与质量检查为不可覆盖的基线')
    freeze.add_argument('--report', required=True, type=Path)
    freeze.add_argument('--quality', required=True, type=Path)
    freeze.add_argument('--label', required=True)
    freeze.add_argument('--output', required=True, type=Path)
    comparison = commands.add_parser('compare', help='对比同案例的两个冻结基线')
    comparison.add_argument('--baseline', required=True, type=Path)
    comparison.add_argument('--candidate', required=True, type=Path)
    comparison.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command in ('baseline', 'compare'):
            from genshin_assistant.ai.evaluation.baseline import snapshot, write_snapshot, compare
            inputs = [args.report, args.quality] if args.command == 'baseline' else [args.baseline, args.candidate]
            if args.output.resolve() in {p.resolve() for p in inputs}: raise ValueError('输出不能覆盖输入或冻结基线。')
            if args.command == 'baseline':
                value = snapshot(args.report, args.quality, label=args.label)
                write_snapshot(args.output, value)
                print(f"已冻结 {len(value['cases'])} 条案例；未复核结论保持待复核，未知 token 不记为零。")
                print('基线：' + str(args.output)); return 0
            value = compare(args.baseline, args.candidate)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            temporary = args.output.with_name(args.output.name + '.tmp')
            temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            temporary.replace(args.output)
            counts = value['summary']
            print(f"对比完成：{counts['comparable_cases']} 条可比，{counts['incomparable_cases']} 条不可比，新增失败 {counts['new_failed_checks']} 项。")
            print('报告：' + str(args.output))
            return 1 if value['new_failures'] or value['execution_regressions'] or value['incomplete'] else 0
        if args.command == 'check':
            from genshin_assistant.ai.evaluation.checks import evaluate
            inputs = {p.resolve() for p in [*args.paths, args.report, *([args.reviews] if args.reviews else [])]}
            outputs = [args.output, *([args.review_template] if args.review_template else [])]
            if any(p.resolve() in inputs for p in outputs) or len({p.resolve() for p in outputs}) != len(outputs):
                raise ValueError('检查输出不能覆盖输入文件，报告与复核模板须使用不同位置。')
            report, template = evaluate(args.paths, args.report, reviews_path=args.reviews)
            for target, content in [(args.output, report), *([(args.review_template, template)] if args.review_template else [])]:
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(target.name + '.tmp')
                temporary.write_text(json.dumps(content, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                temporary.replace(target)
            counts = report['case_summary']
            print(f"检查完成：{report['selected_cases']} 条；通过 {counts['passed']}，未通过 {counts['failed']}，待人工复核 {counts['review']}。")
            print('报告：' + str(args.output))
            return 1 if counts['failed'] else 0
        if args.command == 'replay':
            if args.case_ids and args.retry_failed:
                parser.error('--case 与 --retry-failed 只能选择一种。')
            if args.output.resolve() in {path.resolve() for path in args.paths}:
                raise ValueError('回放报告不能覆盖输入案例文件。')
            from genshin_assistant.ai.evaluation.replay import run_replay
            args.work_dir.mkdir(parents=True, exist_ok=True)
            report = run_replay(args.paths, case_ids=args.case_ids, previous=args.retry_failed, work_root=args.work_dir, pipeline=not args.single_agent)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            temporary = args.output.with_name(args.output.name + '.tmp')
            temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            temporary.replace(args.output)
            print(f"已回放 {report['selected_cases']} 条案例；完成 {report['completed_cases']} 条，夹具问题 {report['fixture_errors']} 条。")
            print('这里只记录执行过程，尚未评判回答质量。报告：' + str(args.output))
            return 0 if not report['fixture_errors'] else 1
        if args.command == 'schema':
            text = json.dumps(case_schema(), ensure_ascii=False, indent=2) + '\n'
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(text, encoding='utf-8')
                print('案例 Schema 已导出。')
            else:
                print(text, end='')
            return 0
        reports = []; seen = set(); valid = True; total = 0
        for path in args.paths:
            document = load_case_document(path, check_files=args.check_files)
            issues = [asdict(issue) for issue in document.issues]
            for index, case in enumerate(document.cases):
                if isinstance(case, dict) and isinstance(case.get('case_id'), str):
                    if case['case_id'] in seen:
                        issues.append({'path': f'$[{index}].case_id', 'code': 'duplicate_id', 'message': '本次校验的文件中案例编号重复。'})
                    seen.add(case['case_id'])
            total += len(document.cases); valid &= not issues
            reports.append({'file': str(path), 'cases': len(document.cases), 'valid': not issues, 'issues': issues})
        if args.json:
            print(json.dumps({'valid': valid, 'cases': total, 'files': reports}, ensure_ascii=False, indent=2))
        else:
            for report in reports:
                print(f"{report['file']}：{report['cases']} 条案例，" + ('通过' if report['valid'] else '未通过'))
                for issue in report['issues']:
                    print(f"  {issue['path']} [{issue['code']}] {issue['message']}")
        return 0 if valid else 1
    except ImportError:
        print('请在开发环境安装评测依赖：python -m pip install "jsonschema>=4.23,<5"', file=sys.stderr)
        return 2
    except OSError:
        print('离线资源或输出无法读取、写入，请检查文件和输出位置。', file=sys.stderr)
        return 2
    except ValueError as exc:
        if args.command in ('replay', 'check', 'baseline', 'compare'):
            print('离线输入或执行失败：' + str(exc), file=sys.stderr)
            return 2
        raise


if __name__ == '__main__':
    raise SystemExit(main())
