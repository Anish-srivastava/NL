import PyPDF2


def extract_text_from_pdf(pdf_path, prompt="Extract text from this CBC report"):
    with open(pdf_path, 'rb') as file:
        reader = PyPDF2.PdfReader(file)
        text = ''
        for page in reader.pages:
            extracted_text = page.extract_text() or ''
            text += extracted_text

    return text.strip()



