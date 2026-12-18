"""Exercise the real installer HTTP handler with isolated roots and a command recorder."""
import argparse
import importlib.util
from pathlib import Path
import tempfile
import threading
import time

from playwright.sync_api import sync_playwright
from selenium import webdriver
from selenium.webdriver.firefox.service import Service

spec = importlib.util.spec_from_file_location('wizard', Path(__file__).with_name('setup-web.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def exercise(js, capture, root, output):
    def wait(expr):
        for _ in range(100):
            if js('return ' + expr):
                return
            time.sleep(.05)
        raise AssertionError(expr)

    def click(selector):
        wait(f'document.querySelector("{selector}")')
        js(f'document.querySelector("{selector}").click()')

    wait("!document.getElementById('modelImport').hidden")
    click('#modelImport summary')
    wait("document.querySelectorAll('#modelFiles a').length === 3")
    click('#modelBrowse')
    click('#modelDirs button')
    wait(f"document.getElementById('modelFolder').value === '{root}'")
    click('#modelDirs button')
    wait(f"document.getElementById('modelFolder').value === '{root}/models'")
    click('#modelLoad')
    wait("document.getElementById('error').textContent.includes('找不到')")
    for item in module.media_cache.assets():
        with (root / 'models' / item['name']).open('wb') as source:
            source.truncate(item.get('size', 100))
    js("document.getElementById('modelImport').scrollIntoView()")
    capture(str(output))
    click('#modelLoad')
    wait("document.getElementById('result').textContent === '操作完成'")
    click('#modelClear')
    wait("document.getElementById('modelFolder').value === ''")


def run(options):
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder).resolve()
        root = base / 'media'
        base = base / 'portable'
        base.mkdir()
        (root / 'models').mkdir(parents=True)
        (base / '.env').write_text('NAS_AI_SEARCH_MODE=media\n')
        (base / 'scripts').mkdir()
        (base / 'scripts/setup.html').write_bytes((module.ROOT / 'scripts/setup.html').read_bytes())
        (base / 'scripts/nas-ai').write_text('printf "%s\\n" "$@" >> commands.txt\n')
        module.ROOT = module.manage.ROOT = base
        wizard = module.Wizard([root])
        with module.ThreadingHTTPServer(('127.0.0.1', 0), module.handler_for(wizard)) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            url = f'http://127.0.0.1:{server.server_port}/#{wizard.token}'
            options.output.mkdir(exist_ok=True, parents=True)
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=options.chromium)
                page = browser.new_page(viewport={'width':390,'height':844})
                page.goto(url)
                exercise(lambda expr: page.evaluate('() => {' + expr + '}'),
                         lambda path: page.screenshot(path=path),root,options.output/'chrome.png')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                browser.close()
            for file in (root / 'models').iterdir():
                file.unlink()
            wizard.result = ''
            ff = webdriver.FirefoxOptions()
            ff.binary_location = options.firefox
            ff.add_argument('-headless')
            with webdriver.Firefox(options=ff, service=Service(options.gecko)) as browser:
                browser.get(url)
                exercise(browser.execute_script,browser.save_screenshot,root,options.output/'firefox.png')
            server.shutdown()
        assert (base / 'commands.txt').read_text().splitlines() == ['import-models', str(root / 'models')]*2
        print('Chromium and Firefox model picker, pinned links, missing file, retry and command handoff passed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    for name in ('chromium', 'firefox', 'gecko'):
        parser.add_argument('--'+name, required=True)
    run(parser.parse_args())
