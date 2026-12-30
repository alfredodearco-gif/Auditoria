import re,numpy as np,soundfile as sf
from kokoro_onnx import Kokoro
k=Kokoro("k.onnx","voices.bin")
T=["Nueva Ley de Rescate Económico: cuatro cambios que debe conocer.",
"Uno. La renta de las empresas sube al cuarenta por ciento en dos mil veintisiete y dos mil veintiocho, desde treinta y ocho mil u, ve, té de renta líquida gravable.",
"Dos. Nuevo tramo del nueve por ciento para personas naturales: rentas gravables de más de setecientas veinte, y hasta mil noventa u, ve, té.",
"Tres. Se deroga el impuesto al patrimonio. Lo causado antes de enero de dos mil veintisiete se sigue debiendo.",
"Cuatro. Noventa y cinco por ciento menos en sanciones con la Dian, si estaba en mora al treinta de septiembre y paga todo el impuesto, con intereses al cinco por ciento anual, hasta el treinta de junio de dos mil veintisiete.",
"¿Cuál le afecta a usted? Guarde y comparta."]
for i,t in enumerate(T):
    a,sr=k.create(t,voice="em_alex",speed=1.08,lang="es-419")
    nz=np.where(abs(a)>.01)[0]; a=a[max(0,nz[0]-600):nz[-1]+1500]
    sf.write(f"n{i}.wav",a,sr); print(i,round(len(a)/sr,2))
