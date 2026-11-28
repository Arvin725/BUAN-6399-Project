# BankAI

**English** | [繁體中文](README.zh-TW.md)

**Explore how banks use AI — from their first announcements to reported progress.**

BankAI brings together public bank disclosures, annual reports, and related evidence in one research website. Instead of reading dozens of documents separately, you can follow an AI initiative over time, compare what a bank originally announced with what it reported later, and open the original sources to check the findings yourself.

Our research covers Bank of America, Citigroup, Wells Fargo, and U.S. Bancorp.

![BankAI Research Insights](docs/images/bankai-insights-en.png)

## 1. Getting started

BankAI runs on your own computer and opens in a desktop web browser. You do not need an API key to explore the included research or register documents.

**Before you begin:** use a Windows or macOS computer, a modern browser, and an internet connection for the first installation. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) to set up Python and the required packages.

### Download and install

1. Open the BankAI GitHub repository. Select **Code → Download ZIP** and extract the complete project into a folder. If you already use Git, you can clone the repository instead.
2. Open PowerShell (Windows) or Terminal (macOS) in the extracted folder containing `pyproject.toml` and `uv.lock`.
3. Run the following command to install the required packages:

   ```sh
   uv sync --locked --no-dev --python 3.12
   ```

   The first installation may take a few minutes. You only need to repeat it when the required packages change.

### Restore the included research

In the repository's **Releases** section, download `BankAI_Research_Data.zip` from the release matching the source code you downloaded. Keep it outside the project folder, then run the following command from the project folder (replace the path with your actual download location):

```sh
uv run --locked --no-dev --python 3.12 python bankai_release_data.py restore "/path/to/BankAI_Research_Data.zip"
```

This restores the research database and original documents without re-running AI analysis. Use a fresh project folder; the restore tool refuses to overwrite different existing data. The same application and permission checks are used for everyone.

### Launch BankAI

From the same folder, run:

```sh
uv run --locked --no-dev --python 3.12 streamlit run demo/bankai.py --server.address 127.0.0.1
```

Open [http://127.0.0.1:8501](http://127.0.0.1:8501) in your browser. If the terminal displays a different local URL, use that address instead.

Keep the terminal open while using BankAI. To close the app, press `Ctrl+C` in the terminal. Run the launch command again whenever you want to reopen it.

If the existing findings are missing, restore the research data as described above. You do not need to re-run the analysis.

## 2. Explore the website

Use the navigation bar to move between the three main pages. Select **EN / 繁中** to switch the website language at any time.

### Research Insights

Start here to explore the research results.

- Choose a bank and an AI initiative to narrow down the results.
- Compare earlier announcements with subsequent disclosures and evidence.
- Follow the timeline to see how the initiative developed.
- Open the evidence and original source to read the supporting passages in context.

The main research view focuses on initiatives with follow-up evidence. It does not treat every announcement as a completed outcome.

### Analyze Documents

![BankAI Analyze Documents](docs/images/bankai-analyze-en.png)

Use this page to add a bank disclosure and check its processing progress.

1. Select a PDF, HTML, MHTML, or TXT file.
2. Confirm the bank that issued the document. Add the publication date and source URL if available.
3. Select **Register and plan for free** to save the document and prepare it for analysis.
4. Choose the document in the progress area to review its current status and available next steps.

Registration and reading plans are free. New AI analysis uses a paid API and requires the project's spending approval. Newly identified findings may need source review before they appear in Research Insights. A completed reading bar does not mean that every finding has been approved.

### Document Library

![BankAI Document Library](docs/images/bankai-library-en.png)

Use the library when you want to find a particular annual report, press release, or other public disclosure.

- Search by document name or filter by bank.
- Sort the documents and select one to view its details, publication date, and reading status.
- Open the original source URL or download the available original document.

## 3. API setup (optional)

Skip this section if you only want to browse the research, inspect evidence, or register documents.

For authorized paid analysis, use your own OpenAI API key. Create a file named `.env` in the BankAI project folder and add:

```dotenv
OPENAI_API_KEY=your_own_api_key
```

Replace the placeholder with your own key and restart BankAI. Never upload this file to GitHub or share the key with another person.

An API key alone does not authorize paid processing. BankAI retains project-owner approval and review controls. If an analysis action is disabled or awaiting approval, contact the project owner before proceeding. API usage is billed separately by the provider; it is not included with a ChatGPT subscription.

## 4. Common questions

| Problem | What to do |
| --- | --- |
| `uv` is not recognized | Install uv, then reopen the terminal. |
| The website does not open | Check the terminal for errors and use the local URL it displays. Keep the terminal running. |
| The research results are missing | Restore the matching research data ZIP as described above. |
| The analysis button is disabled | Check the document status and contact the project owner if paid processing requires approval. |
| I want to update BankAI | Back up your local research data and `.env` before replacing project files. Run the installation command again if the dependencies changed. |

Each installation uses its own local data. Adding a document on your computer does not change someone else's copy. Use public documents only; do not upload confidential bank or customer information.

BankAI organizes and compares publicly reported evidence. A reported improvement is not necessarily proof of a causal or financial impact, so check the original sources when interpreting the results.

## About the project

BUAN 6399 · The University of Texas at Dallas

BankAI is a course research project exploring the adoption and development of AI in banking.

UI design informed by [Unslop](https://github.com/heydamir/unslop) by Damir Sokolovsky (CC BY 4.0).
