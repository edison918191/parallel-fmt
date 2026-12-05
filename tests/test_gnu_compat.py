#!/usr/bin/env python3
"""Report formatter compatibility separately from scheduling regressions."""
import argparse
import pathlib
import subprocess
from test_part1_regression import corpus, fuzz_cases

ROOT = pathlib.Path(__file__).resolve().parents[1]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--baseline')
    args = ap.parse_args()
    fixtures = [(name, data) for name, data, _ in corpus()] + list(fuzz_cases())
    fixtures += [(p.name, p.read_bytes()) for p in sorted((ROOT / 'tests').glob('*.txt'))]
    fixtures += [('tab-state diagnostic', b'word\tone two three four five six seven eight nine ten\n\n'
                  b'        First second third fourth fifth sixth seventh eighth ninth\n')]
    matches = diffs = 0
    for name, data in fixtures:
        for width in (40, 80, 120):
            options = ['-w', str(width)]
            actual = subprocess.check_output([str(ROOT / 'parallel_fmt'), *options], input=data, timeout=10)
            if args.baseline:
                original = subprocess.check_output([args.baseline, *options], input=data, timeout=10)
                assert original == actual, (name, width, 'scheduling regression')
            gnu = subprocess.check_output(['fmt', *options], input=data, timeout=10)
            if actual == gnu:
                matches += 1
            else:
                diffs += 1
                first = next((i for i, (a, b) in enumerate(zip(actual, gnu)) if a != b), min(len(actual), len(gnu)))
                print('GNU DIFF:', name, 'width=', width, 'first_byte=', first)
    print('GNU compatibility:', matches, 'MATCH,', diffs, 'DIFF;',
          'all differences also occur in original' if args.baseline else 'baseline not supplied')

if __name__ == '__main__':
    main()
