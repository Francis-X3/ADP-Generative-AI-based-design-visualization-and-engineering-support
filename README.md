# ADP Generative AI based design visualization and engineering support

## How to run it (on WS2)

Cloning the code is not quite enough on its own. The Python packages, the AI models (around 40 GB) and the voice are set up by a script, so they are not stored in git.

**The first time**, run this on WS2:

```bash
git clone https://git.ptw.maschinenbau.tu-darmstadt.de/E.Cicek/adp_multimodalai_2627.git ptw-design-agent
cd ptw-design-agent
bash deploy/setup_ws2.sh
```

The script prepares everything for you and checks that every AI agent answers. If you ever need to install the packages again, this is the line:

```bash
pip install -r requirements.txt
```

**Every time after that:**

1. Start the app on WS2: `bash deploy/start_app.sh`
2. On your laptop, open a second window and connect with your own PTW username (for example `Y.Akinci`):
   `ssh -N -L 8502:127.0.0.1:8502 <your-username>@cip-workstation02.ptw.maschinenbau.tu-darmstadt.de`
   It will look like it is stuck. That is fine, just leave it open. (If you started the app on another port, e.g. `bash deploy/start_app.sh 8503`, use `8503:127.0.0.1:8503` and open http://localhost:8503.)
3. Open http://localhost:8502 in your browser.

**When you are finished**, please free the graphics card for the others on WS2:

```bash
pkill -u $USER -f streamlit; pkill -u $USER -f 'ollama serve'
```

**Changed some code?** Restart the app (Ctrl+C, then start it again). It only reads the code when it starts.

## What it can't do (yet)

| Limit | Why | What you can do |
|---|---|---|
| Only one person can run it on WS2 at a time | The ports are fixed | One person runs it and the others connect to it |
| Everyone who installs it downloads about 40 GB | The models go into your own home folder | Share one model folder, if the lab allows it |
| It needs Linux and a big NVIDIA graphics card | The main model alone needs about 20 GB of graphics memory | Use your laptop only to view the app |
| The data is approximate | Machine sizes and material values are not verified yet | Check them against the FlowFactory file |
| The AI can get things wrong | Code checks and a second AI review every result, but not perfectly | That is why you approve every step |
#.....