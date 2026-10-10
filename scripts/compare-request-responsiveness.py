"""Offline before/after checks against actual Git baseline sources; no checkout or account access."""
import argparse,json,os,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from importlib.util import spec_from_file_location,module_from_spec
spec=spec_from_file_location('resource_compare',ROOT/'scripts/compare-resource-safety.py');helper=module_from_spec(spec);spec.loader.exec_module(helper)
TESTS=('test_token_authorization.TokenAuthorizationTests.test_valid_cookie_octets_survive_app_authorization_exactly',
       'test_login_polling.LoginPollingTests.test_slow_member_does_not_delay_other_member')
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--baseline-ref',default='b73d0ac')
    p.add_argument('--dotnet',default='dotnet');p.add_argument('--framework',default='net8.0');p.add_argument('--output-dir',type=Path,required=True);args=p.parse_args()
    args.output_dir.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='genshin-rpc-comparison-') as directory:
        tmp=Path(directory)
        for name in ('miyoushe_panels.py','qq_bot.py','native_service.py','native_ui/NativeClient.cs'):
            (tmp/Path(name).name).write_bytes(subprocess.check_output(['git','show',args.baseline_ref+':'+name],cwd=ROOT))
        before=helper.check(tmp,TESTS,args.output_dir/'before.log');after=helper.check(ROOT,TESTS,args.output_dir/'after.log')
        transport={}
        for label,source in (('before',tmp/'NativeClient.cs'),('after',ROOT/'native_ui/NativeClient.cs')):
            target=tmp/label;target.mkdir()
            command=[args.dotnet,'build',str(ROOT/'native_ui/checks/NativeRpc/Comparison.csproj'),'-p:CheckTargetFramework='+args.framework,
                     '-p:NativeClientSource='+str(source),'-p:BaseIntermediateOutputPath='+str(target/'obj')+os.sep,
                     '-p:OutputPath='+str(target/'bin')+os.sep,'-p:RestoreSources='+str(target/'packages')]
            env={**os.environ,'DOTNET_CLI_HOME':str(tmp/'dotnet-home'),'DOTNET_CLI_TELEMETRY_OPTOUT':'1','NUGET_PACKAGES':str(tmp/'packages'),'PYTHONDONTWRITEBYTECODE':'1'}
            build=subprocess.run(command,cwd=ROOT,env=env,text=True,capture_output=True)
            (args.output_dir/(label+'-build.log')).write_text(build.stdout+build.stderr)
            if build.returncode:raise RuntimeError('C# build failed; use an installed SDK/target framework; see build log')
            env['BASELINE_SERVICE_SOURCE']=str(tmp/'native_service.py' if label=='before' else ROOT/'native_service.py')
            result=subprocess.run([args.dotnet,str(target/'bin/Comparison.dll'),sys.executable,str(ROOT/'native_ui/checks/NativeRpc/fake_backend.py')],env=env,text=True,capture_output=True,timeout=20)
            (args.output_dir/(label+'-transport.log')).write_text(result.stdout+result.stderr)
            if result.returncode:raise RuntimeError('Transport comparison failed; see log')
            transport[label]=json.loads(result.stdout.splitlines()[-1])
    summary={'baseline':args.baseline_ref,'before':before,'after':after,'transport':transport}
    (args.output_dir/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2));print(json.dumps(summary,ensure_ascii=False,indent=2))
    return int(not(set(before['failed_cases'])==set(TESTS) and not after['failed_cases'] and not after['skipped']
                   and not transport['before']['controls_responsive_before_write_finishes']
                   and transport['after']['controls_responsive_before_write_finishes']
                   and transport['before']['write_count']==transport['after']['write_count']==1))
if __name__=='__main__':sys.exit(main())
