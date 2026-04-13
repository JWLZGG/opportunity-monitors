install:
	pip install -r requirements.txt

test:
	python -m pytest -q

run_crypto:
	python main.py run-crypto --mode live_once

run_crypto_loop:
	python main.py run-crypto --mode live_loop

run_crypto_synth:
	python main.py run-crypto --mode synthetic

run_prediction:
	python main.py run-prediction --mode live_once

run_prediction_loop:
	python main.py run-prediction --mode live_loop

run_prediction_synth:
	python main.py run-prediction --mode synthetic

build_prediction_dataset:
	python main.py build-prediction-dataset

replay_crypto:
	python main.py replay-crypto

replay_prediction:
	python main.py replay-prediction

weekly_report:
	python main.py weekly-report

readiness_report:
	python main.py readiness-report
