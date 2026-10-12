"""Validate content-free request linkage; no account reads, requests or model calls."""
import argparse
import json
from pathlib import Path
from genshin_assistant.common.paths import ASSETS
from genshin_assistant.ai.telemetry import KINDS
from genshin_assistant.ai.evaluation.checks import read_json


from genshin_assistant.ai.journal import validate

def main():
    parser=argparse.ArgumentParser(description='检查匿名请求编号和阶段关联。')
    parser.add_argument('journal',type=Path);parser.add_argument('--output',type=Path)
    parser.add_argument('--require-timings',action='store_true',help='要求每条记录包含新版阶段耗时。')
    parser.add_argument('--require-usage',action='store_true',help='要求每条记录包含逐阶段调用和用量。')
    parser.add_argument('--require-failures',action='store_true',help='要求每条记录包含新版失败归因字段。')
    args=parser.parse_args()
    if args.output and args.output.resolve()==args.journal.resolve():parser.error('校验报告不能覆盖请求记录。')
    try:report=validate(read_json(args.journal),args.require_timings,args.require_usage,args.require_failures)
    except (ValueError,OSError,ImportError):
        print('请求记录校验未通过，请检查文件结构、关联编号和开发环境依赖。');return 1
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(f"请求关联校验通过：{report['requests']} 条；截断记录 {report['incomplete_requests']} 条。")
    return 0

if __name__=='__main__':raise SystemExit(main())
