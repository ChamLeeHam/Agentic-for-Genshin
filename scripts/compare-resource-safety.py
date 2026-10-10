"""Run the same behavioral regressions against a Git baseline and current sources."""
import argparse,json,os,shutil,subprocess,sys,tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SOURCES={
    'core.py':'features/cards/core.py',
    'qq_panel_verifier.py':'bot/panel_verifier.py',
    'miyoushe_captcha_browser.py':'features/panels/captcha_browser.py',
}
IMPORTS={
    'character_panel':'genshin_assistant.features.panels.showcase',
    'panel_metadata':'genshin_assistant.features.panels.metadata',
    'miyoushe':'genshin_assistant.integrations.miyoushe',
    'miyoushe_captcha_browser':'genshin_assistant.features.panels.captcha_browser',
    'verification_http':'genshin_assistant.common.verification_http',
}
TESTS=(
    'tests.features.test_workbook_limits.WorkbookLimitsTests.test_high_ratio_padding_rejected_before_allocation',
    'tests.bot.test_qq_miyoushe_panels.GatewayTests.test_excess_slow_headers_do_not_create_extra_handlers_and_slots_recover',
    'tests.bot.test_qq_miyoushe_panels.GatewayTests.test_finished_challenges_release_member_without_replaying_old_proof',
    'tests.features.test_miyoushe_captcha_browser.BrowserTests.test_retired_browser_cannot_clear_a_new_challenge',
)
RUNNER='''import json,sys,unittest
sys.path.insert(0,sys.argv[1]);sys.path.insert(0,sys.argv[2])
suite=unittest.defaultTestLoader.loadTestsFromNames(json.loads(sys.argv[3]))
result=unittest.TextTestRunner(verbosity=2).run(suite)
failed=sorted({getattr(case,'test_case',case).id() for case,_ in result.failures+result.errors})
print(json.dumps({'run':result.testsRun,'failed_cases':failed,'skipped':len(result.skipped)}))
sys.exit(not result.wasSuccessful())
'''

def check(source,tests,output):
    result=subprocess.run([sys.executable,'-c',RUNNER,str(ROOT),str(source),json.dumps(tests)],
                          cwd=ROOT,text=True,capture_output=True,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
    if output:output.write_text(result.stderr+result.stdout,encoding='utf-8')
    if not result.stdout:
        raise RuntimeError(result.stderr or 'Regression runner produced no result')
    return json.loads(result.stdout.splitlines()[-1])

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-ref',default='aa3f4de')
    parser.add_argument('--output-dir',type=Path,help='Optional logs directory; use drive D: on Windows')
    args=parser.parse_args()
    if os.name=='nt' and args.output_dir and args.output_dir.resolve().drive.upper()!='D:':
        raise ValueError('Comparison logs must stay on D:')
    if args.output_dir:args.output_dir.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='genshin-resource-baseline-') as directory:
        baseline=Path(directory)
        # Only this temporary package changes: the current checkout and user data stay untouched.
        package=baseline/'src'/'genshin_assistant'
        shutil.copytree(ROOT/'src'/'genshin_assistant',package,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        for source,destination in SOURCES.items():
            content=subprocess.check_output(['git','show',args.baseline_ref+':'+source],cwd=ROOT).decode('utf-8')
            for old,new in IMPORTS.items():content=content.replace('from '+old+' import ','from '+new+' import ')
            (package/destination).write_text(content,encoding='utf-8')
        before=check(baseline/'src',TESTS,args.output_dir/'before.log' if args.output_dir else None)
        after=check(ROOT/'src',TESTS,args.output_dir/'after.log' if args.output_dir else None)
    print(json.dumps({'baseline':args.baseline_ref,'before':before,'after':after},ensure_ascii=False,indent=2))
    return 0 if (before['run']==after['run']==len(TESTS) and set(before['failed_cases'])==set(TESTS)
                 and not after['failed_cases'] and not after['skipped']) else 1

if __name__=='__main__':sys.exit(main())
