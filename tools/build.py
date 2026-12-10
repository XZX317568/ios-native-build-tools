"""Build a Unity Xcode export on macOS and package an explicitly unsigned IPA.

This candidate must be signed by the user's installation tool. No account,
profile, paid service, upload, or public distribution is invoked here.
"""
import argparse,json,os,plistlib,shutil,subprocess,sys,time,zipfile
from pathlib import Path

def run(args,*,env=None,log=None):
    return subprocess.run(args,check=True,env=env,stdout=log or subprocess.PIPE,
        stderr=subprocess.STDOUT,text=True).stdout

def verify_app(app):
    info=plistlib.loads((app/'Info.plist').read_bytes())
    if info.get('CFBundleIdentifier')!='local.scheduleone.ios':raise RuntimeError('Unexpected bundle identity')
    if info.get('CFBundleSupportedPlatforms')!=['iPhoneOS']:raise RuntimeError('Expected device iPhoneOS app')
    if info.get('DTPlatformName')!='iphoneos':raise RuntimeError('Simulator or unknown SDK artifact')
    executable=app/info['CFBundleExecutable']
    binaries=[executable,app/'Frameworks/UnityFramework.framework/UnityFramework']
    for binary in binaries:
        if not binary.is_file():raise RuntimeError('Missing native binary: '+str(binary))
        architectures=run(['xcrun','lipo','-archs',str(binary)]).strip().split()
        if architectures!=['arm64']:raise RuntimeError('Unexpected architectures: '+str(architectures))
    if not any((p/'globalgamemanagers').is_file() for p in [app/'Data',app/'Frameworks/UnityFramework.framework/Data']):
        raise RuntimeError('Unity game data is missing')
    return info

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('export',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--developer-dir',type=Path,required=True)
    args=p.parse_args()
    if sys.platform!='darwin':raise RuntimeError('Native iOS compilation requires macOS and Xcode')
    project=args.export.resolve();output=args.output.resolve()
    manifest=json.loads((project/'schedule-i-export.json').read_text())
    if not manifest.get('exportCompleted') or manifest.get('errors')!=0:raise RuntimeError('Unity export was not successful')
    expected={'Assets/Scenes/Menu.unity','Assets/Scenes/Main.unity','Assets/Scenes/Tutorial.unity'}
    if set(manifest.get('scenes',[]))!=expected:raise RuntimeError('Full game scene set missing')
    if not (project/'Unity-iPhone.xcodeproj').is_dir():raise RuntimeError('Xcode project is missing')
    if output.exists():raise RuntimeError('Use a new output directory; existing builds are preserved')
    if not (args.developer_dir/'usr/bin/xcodebuild').is_file():raise RuntimeError('Invalid Xcode developer directory')
    if shutil.disk_usage(output.parent).free<30*1024**3:raise RuntimeError('Need 30 GiB free before native build')
    os.environ['DEVELOPER_DIR']=str(args.developer_dir.resolve())
    for tool_name in ('process_symbols.sh','usymtool','usymtoolarm64','lzma','MapFileParser.sh'):
        tool_path=project/tool_name
        if tool_path.is_file():
            tool_path.chmod(tool_path.stat().st_mode|0o111)
    output.mkdir(parents=True)
    report={'startedAt':time.strftime('%Y-%m-%dT%H:%M:%S%z'),'export':str(project),'deviceTested':False,
        'signed':False,'requiresResigning':True,'nativeBuildPassed':False,'ipa':None}
    try:
        report['xcode']=run(['xcodebuild','-version']).strip()
        report['sdk']=run(['xcrun','--sdk','iphoneos','--show-sdk-version']).strip()
        derived=output/'DerivedData'
        command=['nice','-n','10','xcodebuild','-project',str(project/'Unity-iPhone.xcodeproj'),'-scheme','Unity-iPhone',
            '-configuration','Release','-sdk','iphoneos','-destination','generic/platform=iOS','-jobs','2',
            '-derivedDataPath',str(derived),'CODE_SIGNING_ALLOWED=NO','CODE_SIGNING_REQUIRED=NO','CODE_SIGN_IDENTITY=',
            'ARCHS=arm64','ONLY_ACTIVE_ARCH=NO','IPHONEOS_DEPLOYMENT_TARGET=15.0','build']
        with (output/'build.log').open('w') as log:run(command,log=log)
        apps=list((derived/'Build/Products/Release-iphoneos').glob('*.app'))
        if len(apps)!=1:raise RuntimeError('Expected exactly one compiled application')
        app=apps[0];info=verify_app(app)
        report.update(nativeBuildPassed=True,bundleIdentifier=info['CFBundleIdentifier'],minimumOS=info.get('MinimumOSVersion'))
        ipa=output/'Schedule-I-ios-candidate-unsigned.ipa'
        partial=output/(ipa.name+'.partial')
        with zipfile.ZipFile(partial,'w',compression=zipfile.ZIP_STORED,allowZip64=True) as z:
            for file in sorted(app.rglob('*')):
                if file.is_symlink():raise RuntimeError('Review symlink packaging before delivery: '+str(file))
                if file.is_file():z.write(file,'Payload/'+app.name+'/'+file.relative_to(app).as_posix())
        # Read the packaged manifest; the ZIP implementation writes entry CRCs.
        with zipfile.ZipFile(partial) as z:
            packaged=plistlib.loads(z.read('Payload/'+app.name+'/Info.plist'))
            if packaged['CFBundleIdentifier']!=info['CFBundleIdentifier']:raise RuntimeError('Packaged bundle mismatch')
        partial.rename(ipa)
        report.update(ipa=str(ipa),ipaBytes=ipa.stat().st_size)
    except Exception as error:
        report['error']=str(error);raise
    finally:
        (output/'build-result.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))

if __name__=='__main__':main()
