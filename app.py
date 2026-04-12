import os
import json
import re
import requests

from flask import Flask, jsonify, render_template, request
from flask_cors import CORS
from groq import Groq
from dotenv import load_dotenv

from test import extract_text_from_pdf

load_dotenv()
load_dotenv("backend/.env")


def extract_json(data):
    if not data:
        return None

    try:
        return json.loads(data)
    except json.JSONDecodeError:
        pass

    fenced_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", data, re.IGNORECASE)
    if fenced_match:
        json_str = fenced_match.group(1).strip()
        try:
            return json.loads(json_str)
        except json.JSONDecodeError:
            pass

    # Fallback: extract the largest JSON-like object from mixed text
    object_match = re.search(r"\{[\s\S]*\}", data)
    if object_match:
        json_str = object_match.group(0).strip()
        try:
            return json.loads(json_str)
        except json.JSONDecodeError as e:
            print("Invalid JSON after fallback parsing:", e)
            return None

    print("No JSON object found in model response")
    return None

folder_path = 'files'
if not os.path.exists(folder_path):
    os.makedirs(folder_path)

def get_completion_0(data , prompt):
    user_prompt = f"{prompt}. here is the data : {data}"

    gemini_key = os.getenv("GEMINI_API_KEY")
    if gemini_key:
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": user_prompt}
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0.01
            }
        }

        model_names = [
            "gemini-2.5-flash",
            "gemini-2.5-pro",
            "gemini-2.0-flash",
            "gemini-2.0-flash-lite",
            "gemini-2.0-flash-001",
            "gemini-2.0-flash-lite-001"
        ]

        last_error = None
        had_rate_limit = False
        had_server_error = False
        for model_name in model_names:
            gemini_url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model_name}:generateContent"
            )
            gemini_response = requests.post(
                gemini_url,
                params={"key": gemini_key},
                json=payload,
                timeout=60
            )

            if gemini_response.status_code == 404:
                last_error = f"Model not found: {model_name}"
                continue

            if gemini_response.status_code == 429:
                had_rate_limit = True
                last_error = "Gemini rate limit/quota exceeded"
                continue

            if gemini_response.status_code == 401:
                raise ValueError("Invalid Gemini API key")

            if gemini_response.status_code >= 500:
                had_server_error = True
                last_error = f"Gemini service unavailable for model: {model_name}"
                continue

            gemini_response.raise_for_status()
            gemini_json = gemini_response.json()

            candidates = gemini_json.get("candidates", [])
            if not candidates:
                raise ValueError("Gemini returned no candidates")

            parts = candidates[0].get("content", {}).get("parts", [])
            text_response = "".join(part.get("text", "") for part in parts).strip()
            if not text_response:
                raise ValueError("Gemini returned empty text")
            return text_response

        groq_key = os.getenv("GROQ_API_KEY")
        if groq_key:
            client = Groq(api_key=groq_key)
            chat_completion = client.chat.completions.create(
                messages=[
                    {"role": "user", "content": user_prompt}
                ],
                model="llama3-70b-8192",
                temperature=0.01
            )
            response = chat_completion.choices[0].message.content
            return response

        if had_rate_limit:
            raise ValueError("Gemini rate limit/quota exceeded. Try again later or use a different API key.")

        if had_server_error:
            raise ValueError("Gemini service is temporarily unavailable. Please retry in a minute.")

        raise ValueError(last_error or "No compatible Gemini model endpoint found")

    groq_key = os.getenv("GROQ_API_KEY")
    if not groq_key:
        raise ValueError("Missing API key: set GEMINI_API_KEY or GROQ_API_KEY")

    client = Groq(api_key=groq_key)
    chat_completion = client.chat.completions.create(
        messages=[
            {"role": "user", "content": user_prompt}
        ],
        model="llama3-70b-8192",
        temperature=0.01
    )
    response = chat_completion.choices[0].message.content
    return response


app = Flask(__name__)
CORS(app, resources={r"/*": {"origins": ["http://localhost:5173", "http://localhost:5174", "http://localhost:5175"]}})


@app.after_request
def add_cors_headers(response):
    origin = request.headers.get("Origin")
    allowed_origins = {"http://localhost:5173", "http://localhost:5174", "http://localhost:5175"}

    if origin in allowed_origins:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"

    return response

def calculate_severity(cbc_data):
    weights = {
        "Hemoglobin (Hb)": 20,
        "Packed Cell Volume (PCV)": 10,
        "Mean Corpuscular Volume (MCV)": 10,
        "Total RBC count": 20,
        "MCH": 10,
        "MCHC": 5,
        "Basophils": 3,
        "Neutrophils": 7,
        "RDW": 7,
        "Total WBC count": 20,
        "Platelet Count": 15,
        "Monocytes": 3,
        "Lymphocytes": 3,
        "Eosinophils": 2
    }
    
    total_weight = sum(weights.values())
    
    total_weighted_severity = 0

    for param, details in cbc_data.get("parameters", {}).items():
        if param in weights and "severity_rating" in details:
            try:
                severity_rating = int(details["severity_rating"])
            except (TypeError, ValueError):
                continue
            weight = weights[param]
            total_weighted_severity += severity_rating * weight
    overall_severity_score = total_weighted_severity / total_weight

    if overall_severity_score <= 1.5:
        severity_level = 1
        assessment = "No Significant Issue"
    elif overall_severity_score <= 2.5:
        severity_level = 2
        assessment = "Mild abnormalities detected"
    elif overall_severity_score <= 3.5:
        severity_level = 3
        assessment = "Follow-up Needed"
    elif overall_severity_score <= 4.5:
        severity_level = 4
        assessment = "Severe abnormalities present"
    else:
        severity_level = 5
        assessment = "Immediate Concern - Consult a doctor"

    return severity_level, assessment


def _find_numeric_value(text, aliases):
    for alias in aliases:
        pattern = rf"{alias}\s*[:\-]?\s*([0-9,]+(?:\.[0-9]+)?)"
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            try:
                return float(match.group(1).replace(',', ''))
            except ValueError:
                continue
    return None


def build_fallback_cbc_analysis(report_text, reason):
    extractor_specs = {
        "Hemoglobin (Hb)": {
            "pattern": r"hemoglobin\s+([0-9,]+(?:\.[0-9]+)?)\s+g/dl",
            "multiplier": 1.0,
            "unit": "g/dL",
            "normal": (12.0, 16.0),
        },
        "Total WBC count": {
            "pattern": r"total\s+leukocyte\s+count\s+([0-9,]+(?:\.[0-9]+)?)\s+cumm",
            "multiplier": 1 / 1000.0,
            "unit": "10^3/uL",
            "normal": (4.0, 11.0),
        },
        "Platelet Count": {
            "pattern": r"platelet\s+count\s+([0-9,]+(?:\.[0-9]+)?)\s+lakhs/cumm",
            "multiplier": 100.0,
            "unit": "10^3/uL",
            "normal": (150.0, 450.0),
        },
        "Total RBC count": {
            "pattern": r"total\s+rbc\s+count\s+([0-9,]+(?:\.[0-9]+)?)\s+million/cumm",
            "multiplier": 1.0,
            "unit": "10^6/uL",
            "normal": (3.8, 5.8),
        },
    }

    alias_specs = {
        "Hemoglobin (Hb)": {
            "aliases": [r"hemoglobin", r"\bhb\b"],
            "unit": "g/dL",
            "normal": (12.0, 16.0),
        },
        "Total WBC count": {
            "aliases": [r"total\s*wbc\s*count", r"\bwbc\b"],
            "unit": "10^3/uL",
            "normal": (4.0, 11.0),
        },
        "Platelet Count": {
            "aliases": [r"platelet\s*count", r"\bplatelets?\b"],
            "unit": "10^3/uL",
            "normal": (150.0, 450.0),
        },
        "Total RBC count": {
            "aliases": [r"total\s*rbc\s*count", r"\brbc\b"],
            "unit": "10^6/uL",
            "normal": (3.8, 5.8),
        },
    }

    parameters = {}
    for param, spec in alias_specs.items():
        value = None

        extractor = extractor_specs.get(param)
        if extractor:
            match = re.search(extractor["pattern"], report_text, re.IGNORECASE)
            if match:
                try:
                    raw_value = float(match.group(1).replace(',', ''))
                    value = raw_value * extractor["multiplier"]
                except ValueError:
                    value = None

        if value is None:
            value = _find_numeric_value(report_text, spec["aliases"])

        if value is None:
            continue

        low, high = spec["normal"]
        if low <= value <= high:
            status = "Normal"
            severity = 1
            possible = ["No significant abnormality detected"]
        elif value < low:
            status = "Mild" if value >= low * 0.9 else "Moderate"
            severity = 2 if status == "Mild" else 3
            possible = ["Value below normal range"]
        else:
            status = "Mild" if value <= high * 1.1 else "Moderate"
            severity = 2 if status == "Mild" else 3
            possible = ["Value above normal range"]

        parameters[param] = {
            "value": value,
            "unit": spec["unit"],
            "status": status,
            "severity_rating": severity,
            "possible_conditions": possible,
            "recommendations": {
                "dietary_changes": "Maintain a balanced diet rich in iron, folate, and protein.",
                "lifestyle_changes": "Hydrate well and repeat CBC with your clinician if symptoms persist.",
                "medical_attention": "Consult a doctor for clinical correlation.",
            },
        }

    cbc_analysis = {
        "CBC_Analysis": {
            "parameters": parameters,
            "overall_urgency_rating": 2,
            "final_assessment": "Preliminary automated fallback analysis",
            "general_recommendations": {
                "dietary": "Use a nutrient-rich diet and continue hydration.",
                "lifestyle": "Sleep adequately and avoid self-medication.",
                "medical_guidance": "Share this report with a qualified doctor.",
            },
            "analysis_source": "fallback-parser",
            "analysis_note": f"Primary AI model unavailable: {reason}",
        }
    }

    severity_level, assessment = calculate_severity(cbc_analysis.get("CBC_Analysis", {}))
    cbc_analysis["CBC_Analysis"]["overall_urgency_rating"] = severity_level
    cbc_analysis["CBC_Analysis"]["final_assessment"] = assessment
    return cbc_analysis


def normalize_json_values(data, precision=2):
    if isinstance(data, dict):
        return {key: normalize_json_values(value, precision) for key, value in data.items()}
    if isinstance(data, list):
        return [normalize_json_values(item, precision) for item in data]
    if isinstance(data, float):
        rounded = round(data, precision)
        if abs(rounded - int(rounded)) < 1e-9:
            return int(rounded)
        return rounded
    return data

def format_cbc_analysis_to_text(cbc_analysis):
    text_output = "Complete Blood Count (CBC) Analysis Report\n"
    text_output += "========================================\n\n"
    
    parameters = cbc_analysis.get("CBC_Analysis", {}).get("parameters", {})
    for param, details in parameters.items():
        text_output += f"Parameter: {param}\n"
        text_output += f"  - Value: {details.get('value', 'N/A')} {details.get('unit', '')}\n"
        text_output += f"  - Status: {details.get('status', 'N/A')}\n"
        text_output += f"  - Severity Rating: {details.get('severity_rating', 'N/A')}\n"
        text_output += f"  - Possible Conditions: {', '.join(details.get('possible_conditions', ['N/A']))}\n"
        text_output += "  - Recommendations:\n"
        recommendations = details.get('recommendations', {})
        text_output += f"    * Dietary Changes: {recommendations.get('dietary_changes', 'N/A')}\n"
        text_output += f"    * Lifestyle Changes: {recommendations.get('lifestyle_changes', 'N/A')}\n"
        text_output += f"    * Medical Attention: {recommendations.get('medical_attention', 'N/A')}\n"
        text_output += "\n"
    
    overall_urgency_rating = cbc_analysis.get("CBC_Analysis", {}).get("overall_urgency_rating", "N/A")
    final_assessment = cbc_analysis.get("CBC_Analysis", {}).get("final_assessment", "N/A")
    text_output += f"Overall Urgency Rating: {overall_urgency_rating}\n"
    text_output += f"Final Assessment: {final_assessment}\n\n"
    
    general_recommendations = cbc_analysis.get("CBC_Analysis", {}).get("general_recommendations", {})
    text_output += "General Recommendations:\n"
    text_output += f"  - Dietary: {general_recommendations.get('dietary', 'N/A')}\n"
    text_output += f"  - Lifestyle: {general_recommendations.get('lifestyle', 'N/A')}\n"
    text_output += f"  - Medical Guidance: {general_recommendations.get('medical_guidance', 'N/A')}\n"
    
    return text_output

@app.route('/CBC_report', methods=["POST"])
def CBC_report():
    try:
        if 'report' not in request.files:
            return jsonify({"message": "No report file was uploaded"}), 400

        prompt_extract = """You are given a pathology report in text format. Extract the relevant values for the Complete Blood Count (CBC) and format them in JSON. Ensure each value is associated with its correct unit and ignore unnecessary information."""

        file = request.files['report']
        filepath = 'files/'
        filename = file.filename
        filepath = os.path.join(filepath, filename)
        file.save(filepath)
        
        data = extract_text_from_pdf(filepath, prompt=prompt_extract)
        
        prompt_analysis = """
    You are a medical AI assistant specializing in hematology and blood analysis. Given a patient's CBC (Complete Blood Count) data in JSON format, analyze each parameter against predefined thresholds to determine severity, associated conditions, and personalized recommendations.

    ### Analysis Process:
    1. **Threshold-based Evaluation:**
       - Compare each parameter against normal and critical ranges.
       - Assign severity ratings based on deviations:
         - **1**: Normal values
         - **2**: Mild abnormalities
         - **3**: Moderate deviations
         - **4**: Significant deviations
         - **5**: Critical values requiring immediate attention
       - Identify specific conditions associated with each abnormal value.

    2. **Comprehensive Report:**
       - **Parameter-wise analysis**:
         - Status of each parameter (Normal, Mild, Moderate, Severe, Critical)
         - Possible conditions linked to deviations
         - Suggested corrective measures

       - **Overall Urgency Rating**:
         - The highest severity rating among all parameters determines the urgency level.
         - Urgency scale (out of 5):
           - **1-2**: No Significant Issue
           - **3**: Follow-up Needed
           - **4-5**: Immediate Concern

       - **Recommendations**:
         - Dietary and lifestyle changes to improve blood health.
         - When to seek medical attention.
         - If critical, suggest immediate consultation.

    ### Output Format (Strictly Follow JSON Structure):
    {"CBC_Analysis": {
      "parameters": {
        "WBC": {
          "value": "<extracted_value>",
          "unit": "K/µL",
          "status": "Normal / Mild / Moderate / Severe / Critical",
          "severity_rating": "<1-5>",
          "possible_conditions": ["Leukopenia", "Leukocytosis"],
          "recommendations": {
            "dietary_changes": "Increase vitamin C intake to support immunity.",
            "lifestyle_changes": "Maintain hygiene and avoid infections.",
            "medical_attention": "Consult if fever persists."
          }
        }
      },
      "overall_urgency_rating": "Take the value from variable severity level",
      "final_assessment": "No Significant Issue / Follow-up Needed / Immediate Concern",
      "general_recommendations": {
        "dietary": "Iron, folate, and vitamin B12-rich diet recommended.",
        "lifestyle": "Regular check-ups, hydration, and balanced diet.",
        "medical_guidance": "Seek immediate medical help if symptoms worsen."
      }
    }}

    Important:
    - Return only valid JSON.
    - Do not wrap the response in markdown or code fences.
    - Do not include explanations before or after the JSON.
    """
        
        try:
            response = get_completion_0(data=data, prompt=prompt_analysis)
            cbc_analysis = extract_json(response)
        except Exception as model_error:
            fallback = build_fallback_cbc_analysis(data, str(model_error))
            return jsonify(normalize_json_values(fallback)), 200

        if not cbc_analysis or "CBC_Analysis" not in cbc_analysis:
            fallback = build_fallback_cbc_analysis(
                data,
                "Model returned invalid JSON response"
            )
            fallback["CBC_Analysis"]["raw_model_response_preview"] = str(response)[:300]
            return jsonify(normalize_json_values(fallback)), 200

        severity_level, assessment = calculate_severity(cbc_analysis.get("CBC_Analysis", {}))
        print(severity_level, assessment)
        cbc_analysis["CBC_Analysis"]["overall_urgency_rating"] = severity_level
        cbc_analysis["CBC_Analysis"]["final_assessment"] = assessment

        return jsonify(normalize_json_values(cbc_analysis))
    except Exception as error:
        print("CBC_report error:", error)
        return jsonify({"message": "CBC analysis failed", "error": str(error)}), 500

def format_cbc_analysis_to_html(cbc_analysis):
    html_output = """
    <div class="report-container">
        <h2>Complete Blood Count (CBC) Analysis Report</h2>
        <div class="report-section">
            <h3>Parameters Analysis</h3>
            <ul>
    """

    parameters = cbc_analysis.get("CBC_Analysis", {}).get("parameters", {})
    for param, details in parameters.items():
        html_output += f"""
        <li>
            <strong>{param}</strong>
            <ul>
                <li>Value: {details.get('value', 'N/A')} {details.get('unit', '')}</li>
                <li>Status: {details.get('status', 'N/A')}</li>
                <li>Severity Rating: {details.get('severity_rating', 'N/A')}</li>
                <li>Possible Conditions: {', '.join(details.get('possible_conditions', ['N/A']))}</li>
                <li>Recommendations:
                    <ul>
                        <li>Dietary Changes: {details.get('recommendations', {}).get('dietary_changes', 'N/A')}</li>
                        <li>Lifestyle Changes: {details.get('recommendations', {}).get('lifestyle_changes', 'N/A')}</li>
                        <li>Medical Attention: {details.get('recommendations', {}).get('medical_attention', 'N/A')}</li>
                    </ul>
                </li>
            </ul>
        </li>
        """

    html_output += """
            </ul>
        </div>
        <div class="report-section">
            <h3>Overall Assessment</h3>
            <p><strong>Urgency Rating:</strong> {overall_urgency_rating}</p>
            <p><strong>Final Assessment:</strong> {final_assessment}</p>
        </div>
        <div class="report-section">
            <h3>General Recommendations</h3>
            <ul>
                <li><strong>Dietary:</strong> {dietary}</li>
                <li><strong>Lifestyle:</strong> {lifestyle}</li>
                <li><strong>Medical Guidance:</strong> {medical_guidance}</li>
            </ul>
        </div>
    </div>
    """.format(
        overall_urgency_rating=cbc_analysis.get("CBC_Analysis", {}).get("overall_urgency_rating", "N/A"),
        final_assessment=cbc_analysis.get("CBC_Analysis", {}).get("final_assessment", "N/A"),
        dietary=cbc_analysis.get("CBC_Analysis", {}).get("general_recommendations", {}).get("dietary", "N/A"),
        lifestyle=cbc_analysis.get("CBC_Analysis", {}).get("general_recommendations", {}).get("lifestyle", "N/A"),
        medical_guidance=cbc_analysis.get("CBC_Analysis", {}).get("general_recommendations", {}).get("medical_guidance", "N/A")
    )

    return jsonify(cbc_analysis)
  
@app.route('/')
def index():
    return render_template('index.html')

if __name__ == '__main__':
    app.run(debug=True, port=5001)