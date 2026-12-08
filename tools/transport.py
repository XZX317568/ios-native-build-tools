"""Fetch prepared exports or plugin-check sources; never install Unity modules."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from transfer import extract, join, require_draft, split, validate_export, validate_native_check, validate_parts

def gh(*args, stdout=subprocess.PIPE):
    return subprocess.run(['gh', *args], check=True, stdout=stdout, stderr=subprocess.PIPE).stdout

def context():
    repo = os.environ['GITHUB_REPOSITORY']
    release_id = os.environ.get('RELEASE_ID', '')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo) or not release_id.isdecimal():
        raise ValueError('Invalid repository or draft release ID')
    release = require_draft(json.loads(gh('api', f'repos/{repo}/releases/{release_id}')))
    return repo, release

def download(repo, release, name, target):
    matches = [asset for asset in release['assets'] if asset['name'] == name and asset.get('state') == 'uploaded']
    if len(matches) != 1:
        raise ValueError('Required draft input is missing or ambiguous')
    with Path(target).open('xb') as output:
        gh('api', '-H', 'Accept: application/octet-stream', f'repos/{repo}/releases/assets/{matches[0]["id"]}', stdout=output)

def probe():
    if sys.version_info < (3, 12):
        raise RuntimeError('Python 3.12 or newer is required for archive extraction')
    print('Python ' + sys.version.split()[0])
    for command in [['xcodebuild', '-version'], ['xcrun', '--sdk', 'iphoneos', '--show-sdk-version'],
                    ['xcodebuild', '-checkFirstLaunchStatus'], ['sysctl', '-n', 'hw.memsize']]:
        subprocess.run(command, check=True)
    free = shutil.disk_usage('.').free
    print(json.dumps({'freeDiskGiB': round(free / 1024 ** 3, 2), 'baseNativeDiskReserveSatisfied': free >= 30 * 1024 ** 3,
                      'deviceTested': False, 'gameInputUploaded': False}))

def build(work, check_only=False):
    repo, release = context()
    download(repo, release, 'input.json', work / 'input.json')
    manifest = json.loads((work / 'input.json').read_text())
    rows = validate_parts(manifest)
    unpacked = manifest.get('unpackedBytes')
    expected_kind = 'ios-plugin-check' if check_only else 'unity-ios-export'
    if manifest.get('kind') != expected_kind or not isinstance(unpacked, int) or unpacked <= 0:
        raise ValueError('Input kind or size does not match the requested operation')
    if shutil.disk_usage(work).free < manifest['bytes'] * 2 + unpacked + 30 * 1024 ** 3:
        raise ValueError('Insufficient disk for input, extraction and native build')
    for row in rows:
        download(repo, release, row['name'], work / row['name'])
    archive = work / 'input.tar.gz'
    join(work, manifest, archive)
    for row in rows:
        (work / row['name']).unlink()
    export = extract(archive, work / 'input')
    archive.unlink()
    if check_only:
        native_check(export, work / 'result')
        return
    validate_export(export)
    developer = subprocess.check_output(['xcode-select', '-p'], text=True).strip()
    with (work / 'native-run.log').open('w') as log:
        subprocess.run([sys.executable, str(Path(__file__).with_name('build.py')), str(export), str(work / 'result'),
                        '--developer-dir', developer], stdout=log, stderr=subprocess.STDOUT, check=True)

def native_check(source, output):
    files = validate_native_check(source)
    output.mkdir()
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
    report = {'nativePluginCompilePassed': False, 'nativeBuildPassed': False,
              'deviceTested': False, 'ipa': None, 'objects': [], 'deploymentTarget': '15.0'}
    try:
        with (output / 'build.log').open('w') as log:
            for index, path in enumerate(files):
                target = output / (str(index) + '.o')
                subprocess.run(['xcrun', '--sdk', 'iphoneos', 'clang++', '-arch', 'arm64',
                    '-isysroot', sdk, '-miphoneos-version-min=15.0', '-fobjc-arc', '-fmodules',
                    '-Werror=return-type', '-Werror=unguarded-availability-new', '-c', str(path), '-o', str(target)],
                    stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
                symbols = subprocess.check_output(['xcrun', 'nm', '-g', str(target)], text=True)
                report['objects'].append({'source': path.name, 'symbols': symbols})
        report['nativePluginCompilePassed'] = True
    finally:
        log_path = output / 'build.log'
        report['compilerLogBytes'] = log_path.stat().st_size if log_path.exists() else None
        (output / 'build-result.json').write_text(json.dumps(report, indent=2))

def upload(repo, release, path):
    # Check draft state again immediately before sending any game data.
    latest = require_draft(json.loads(gh('api', f'repos/{repo}/releases/{release["id"]}')))
    gh('release', 'upload', latest['tag_name'], str(path), '--repo', repo)

def send_results(work):
    repo, release = context()
    run = os.environ['GITHUB_RUN_ID'] + '-' + os.environ['GITHUB_RUN_ATTEMPT']
    report_path = work / 'result/build-result.json'
    if report_path.exists():
        report = json.loads(report_path.read_text())
        if report.get('ipa') and report.get('nativeBuildPassed'):
            ipa = Path(report['ipa']).resolve()
            if ipa.parent != (work / 'result').resolve() or ipa.suffix != '.ipa':
                raise ValueError('Unexpected output location')
            manifest = split(ipa, work, 'ipa-' + run)
            manifest.update(file='Schedule-I-ios-candidate-unsigned.ipa', signed=False, requiresResigning=True, deviceTested=False)
            for row in manifest['parts']:
                upload(repo, release, work / row['name'])
            result = work / ('ipa-' + run + '.json')
            result.write_text(json.dumps(manifest, indent=2))
            upload(repo, release, result)
    for relative in ['result/build-result.json', 'result/build.log', 'native-run.log', 'transport-error.json']:
        source = work / relative
        if source.is_file() and source.stat().st_size:
            copy = work / (run + '-' + source.name)
            shutil.copyfile(source, copy)
            upload(repo, release, copy)

def main():
    mode = sys.argv[1]
    if mode == 'probe':
        probe()
        return
    work = Path(os.environ['NATIVE_WORK']).resolve()
    work.mkdir(exist_ok=True)
    try:
        if mode == 'build':
            build(work)
        elif mode == 'native-check':
            build(work, check_only=True)
        elif mode == 'return':
            send_results(work)
        else:
            raise ValueError('Unknown mode')
    except Exception as error:
        # Detailed build output stays in draft files, not public Actions logs.
        diagnostic = work / 'transport-error.json'
        stderr = getattr(error, 'stderr', None)
        diagnostic.write_text(json.dumps({'stage': mode, 'type': type(error).__name__,
            'error': str(error), 'stderr': stderr.decode(errors='replace') if isinstance(stderr, bytes) else stderr,
            'deviceTested': False}, indent=2))
        if mode == 'return':
            try:
                repo, release = context()
                copy = work / (os.environ['GITHUB_RUN_ID'] + '-' + os.environ['GITHUB_RUN_ATTEMPT'] + '-return-error.json')
                shutil.copyfile(diagnostic, copy)
                upload(repo, release, copy)
            except Exception:
                pass  # The public log remains generic if the draft itself cannot be reached.
        print('Native job could not complete. Check the draft diagnostic assets.', file=sys.stderr)
        raise SystemExit(1)

if __name__ == '__main__':
    main()
