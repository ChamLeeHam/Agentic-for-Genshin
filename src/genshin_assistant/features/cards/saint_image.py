"""Conservative local gate for unsolicited QQ images; no OCR or network calls."""
from pathlib import Path
from PIL import Image,ImageOps

def saint_grid_slots(path):
    """Return aligned pointed card slots, or zero for an unrelated image.

    The game's three-column screen has tall cards, pointed upper/lower ends,
    light or luminous blue frames, uniform column spacing and uniform row gaps.
    Rectangular screenshots and ordinary photo grids must not pass this gate.
    """
    import cv2,numpy as np
    try:
        with Image.open(Path(path)) as source:
            if source.format not in ('PNG','JPEG','WEBP') or source.width*source.height>50_000_000:return 0
            image=ImageOps.exif_transpose(source)
            height=round(image.height*428/image.width)
            if not 200<=height<=10000:return 0
            rgb=np.asarray(image.convert('RGB').resize((428,height),Image.Resampling.LANCZOS))
        hsv=cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)
        mask=((hsv[:,:,2]>140)&((hsv[:,:,1]<100)|((hsv[:,:,0]>90)&(hsv[:,:,0]<125)))).astype('uint8')*255
        mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((7,7),np.uint8))
        contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        rects=[]
        for contour in contours:
            x,y,w,h=cv2.boundingRect(contour)
            if not (65<=w<=155 and 2<=h/w<=2.8 and h>=160):continue
            hull=cv2.convexHull(contour)
            if not .70<=cv2.contourArea(hull)/(w*h)<=.92:continue
            filled=np.zeros((h,w),np.uint8);cv2.drawContours(filled,[hull-np.array([[[x,y]]])],-1,1,-1)
            widths=filled.sum(axis=1);middle=float(np.median(widths[round(h*.35):round(h*.65)]))
            if middle<=0:continue
            tip=max(1,round(h*.12))
            if np.mean(widths[:tip])/middle>.78 or np.mean(widths[-tip:])/middle>.80:continue
            rects.append((x,y,w,h))
        if len(rects)<3:return 0
        median_h=float(np.median([r[3] for r in rects]));median_w=float(np.median([r[2] for r in rects]))
        groups=[]
        for rect in sorted(rects,key=lambda r:r[1]+r[3]/2):
            cy=rect[1]+rect[3]/2
            if not groups or abs(cy-np.mean([r[1]+r[3]/2 for r in groups[-1]]))>median_h*.35:groups.append([rect])
            else:groups[-1].append(rect)
        if any(len(group)>3 for group in groups):return 0
        complete=[sorted(group,key=lambda r:r[0]) for group in groups if len(group)==3]
        if not complete:return 0
        centers=[float(np.median([r[c][0]+r[c][2]/2 for r in complete])) for c in range(3)]
        gaps=np.diff(centers)
        if min(gaps)<80 or max(gaps)/min(gaps)>1.2:return 0
        row_y=[float(np.median([r[1]+r[3]/2 for r in group])) for group in groups]
        if len(row_y)>1:
            step=float(np.median(np.diff(row_y)))
            if not median_h*1.02<step<median_h*1.6:return 0
            if any(abs(y-(row_y[0]+round((y-row_y[0])/step)*step))>median_h*.18 for y in row_y):return 0
        aligned=0
        for group in groups:
            columns=set()
            for x,y,w,h in group:
                if not .65*median_w<=w<=1.4*median_w or not .75*median_h<=h<=1.3*median_h:return 0
                column=min(range(3),key=lambda c:abs(x+w/2-centers[c]))
                if column in columns or abs(x+w/2-centers[column])>w*.3:return 0
                columns.add(column);aligned+=1
        return aligned
    except (OSError,ValueError,Image.DecompressionBombError):return 0
