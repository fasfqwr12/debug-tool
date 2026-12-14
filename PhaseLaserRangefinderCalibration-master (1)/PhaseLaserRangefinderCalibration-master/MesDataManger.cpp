#include "MesDataManger.h"
#include <QEventLoop>
#include <QDateTime>
MesDataManger* MesDataManger::obj = nullptr;
MesDataManger::MesDataManger(QObject *parent) : QObject(parent)
{

}



/*
 * FResult: OK/NG
 * curDis: 单位是m
 * sl:<脉宽，距离> 单位是m
 * std_bioazhun: 单位是mm
 */
bool MesDataManger::RangeAccuracy_check(QString FResult, float curDis, QList<std::pair<float,float>> sl,int std_bioazhun,QString FNote)
{
    // 创建网络访问管理器
    QNetworkAccessManager manager;

    // 创建请求对象
    QNetworkRequest request(QUrl("http://139.9.77.203:9080/@server/api/openapi/common-operation/create"));
    request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json;charset=UTF-8");
    request.setRawHeader("Auth-Code", "U80bBNUYyuBTE86IJ312NVyur73hkrnB");

    // 创建JSON对象
    QJsonObject json;
    json["moduleCode"] = "jz_RangeAccuracy_check";
    QJsonObject data;
    data["FStationName"] = FStationName;
    data["FMachineCode"] = FMachineCode;
    data["FSN"] = FSN;
    data["FCheckDate"] = QDateTime::currentDateTime().toString("yyyy-MM-dd");
    data["FCheckUser"] = FCheckUser;
    data["FResult"] = FResult;
    data["FNote"] = FNote;
    data["currentDistance"] = curDis;

    QJsonArray FDetails;
    int index = 1;
    for(auto spair:sl)
    {
        QJsonObject r1;
        r1["FProjectName"] = QString("距离 %1").arg(index);
        r1["Pulsewidth1"] = spair.first;
        r1["FTestValue"] = spair.second;
        if(qAbs(spair.second - curDis)*1000 > std_bioazhun)
            r1["FResult"] = "NG";
        else
            r1["FResult"] = "OK";

        FDetails.append(r1);
    }

    data["FDetails"] = FDetails;
    json["data"] = data;

    QJsonDocument doc(json);
    QByteArray jsonData = doc.toJson();

    // 发送POST请求
    QNetworkReply *reply = manager.post(request, jsonData);

    QEventLoop eventLoop;
    QObject::connect(reply, &QNetworkReply::finished, &eventLoop, &QEventLoop::quit);
    eventLoop.exec(QEventLoop::ExcludeUserInputEvents);
    {
        if (reply->error() == QNetworkReply::NoError) {
            // 请求成功
            QByteArray response = reply->readAll();
            qDebug() << "Response:" << QString(response);
            return  true;
        } else {
            // 请求失败
            qDebug() << "Error:" << reply->errorString();
             return  false;
        }
        reply->deleteLater();
    }

    return false;
}

/*
 * testDistance:测程,单位m
 * TestValue:测试结果，单位m
 * std_bioazhun:标准， 单位mm
*/
bool MesDataManger::rangingDis_check(float testDistance,float TestValue,int std_bioazhun)
{
    // 创建网络访问管理器
    QNetworkAccessManager manager;

    // 创建请求对象
    QNetworkRequest request(QUrl("http://139.9.77.203:9080/@server/api/openapi/common-operation/create"));
    request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json;charset=UTF-8");
    request.setRawHeader("Auth-Code", "U80bBNUYyuBTE86IJ312NVyur73hkrnB");

    // 创建JSON对象
    QJsonObject json;
    json["moduleCode"] = "jz_rangingDis_check";
    QJsonObject data;
    data["FStationName"] = FStationName;
    data["FMachineCode"] = FMachineCode;
    data["FSN"] = FSN;
    data["FCheckDate"] = QDateTime::currentDateTime().toString("yyyy-MM-dd");
    data["FCheckUser"] = FCheckUser;

    QString FResult = "OK";
    if(qAbs(testDistance - TestValue)*1000 >  std_bioazhun)
        FResult = "NG";

    data["ErrorStandard"] = std_bioazhun;
    data["FResult"] = FResult;
    data["FtestDistance"] = testDistance;
    data["FTestValue"] = TestValue;

    json["data"] = data;

    QJsonDocument doc(json);
    QByteArray jsonData = doc.toJson();

    // 发送POST请求
    QNetworkReply *reply = manager.post(request, jsonData);

    QEventLoop eventLoop;
    QObject::connect(reply, &QNetworkReply::finished, &eventLoop, &QEventLoop::quit);
    eventLoop.exec(QEventLoop::ExcludeUserInputEvents);
    {
        if (reply->error() == QNetworkReply::NoError) {
            // 请求成功
            QByteArray response = reply->readAll();
            qDebug() << "Response:" << QString(response);
            return  true;
        } else {
            // 请求失败
            qDebug() << "Error:" << reply->errorString();
             return  false;
        }
        reply->deleteLater();
    }

    return false;
}


bool MesDataManger::alignment_check(QString FResult)
{
    // 创建网络访问管理器
    QNetworkAccessManager manager;

    // 创建请求对象
    QNetworkRequest request(QUrl("http://139.9.77.203:9080/@server/api/openapi/common-operation/create"));
    request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json;charset=UTF-8");
    request.setRawHeader("Auth-Code", "U80bBNUYyuBTE86IJ312NVyur73hkrnB");

    // 创建JSON对象
    QJsonObject json;
    json["moduleCode"] = "jz_alignment_check";
    QJsonObject data;
    data["FStationName"] = FStationName;
    data["FMachineCode"] = FMachineCode;
    data["FSN"] = FSN;
    data["FCheckDate"] = QDateTime::currentDateTime().toString("yyyy-MM-dd");
    data["FCheckUser"] = FCheckUser;
    data["FResult"] = FResult;
    json["data"] = data;

    QJsonDocument doc(json);
    QByteArray jsonData = doc.toJson();

    // 发送POST请求
    QNetworkReply *reply = manager.post(request, jsonData);

    QEventLoop eventLoop;
    QObject::connect(reply, &QNetworkReply::finished, &eventLoop, &QEventLoop::quit);
    eventLoop.exec(QEventLoop::ExcludeUserInputEvents);
    {
        if (reply->error() == QNetworkReply::NoError) {
            // 请求成功
            QByteArray response = reply->readAll();
            qDebug() << "Response:" << QString(response);
            return  true;
        } else {
            // 请求失败
            qDebug() << "Error:" << reply->errorString();
             return  false;
        }
        reply->deleteLater();
    }

    return false;
}

/*
 * FUpperValue:上限
 * FLowerValue:下限
 * FTestValue:测试值
 * dis：当前距离
*/
bool MesDataManger::timeout_check(int FUpperValue,int FLowerValue,int FTestValue,float dis)
{
    // 创建网络访问管理器
    QNetworkAccessManager manager;

    // 创建请求对象
    QNetworkRequest request(QUrl("http://139.9.77.203:9080/@server/api/openapi/common-operation/create"));
    request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json;charset=UTF-8");
    request.setRawHeader("Auth-Code", "U80bBNUYyuBTE86IJ312NVyur73hkrnB");

    // 创建JSON对象
    QJsonObject json;
    json["moduleCode"] = "jz_timeout_check";
    QJsonObject data;
    data["FStationName"] = FStationName;
    data["FMachineCode"] = FMachineCode;
    data["FSN"] = FSN;
    data["FCheckDate"] = QDateTime::currentDateTime().toString("yyyy-MM-dd");
    data["FCheckUser"] = FCheckUser;
    QString FResult = "NG";
    if((FUpperValue >= FTestValue) && (FLowerValue <= FTestValue))
        FResult = "OK";
    data["FResult"] = FResult;
    QJsonArray FDetails;
    QJsonObject r1;
    r1["FProjectName"] = QString::number(dis) + "m 耗时";
    r1["FUpperValue"] = FUpperValue;
    r1["FLowerValue"] = FLowerValue;
    r1["FTestValue"] = FTestValue;
    r1["FResult"] = FResult;
    FDetails.append(r1);
    data["FDetails"] = FDetails;
    json["data"] = data;

    QJsonDocument doc(json);
    QByteArray jsonData = doc.toJson();
    qDebug() << QString(jsonData);

    // 发送POST请求
    QNetworkReply *reply = manager.post(request, jsonData);

    QEventLoop eventLoop;
    QObject::connect(reply, &QNetworkReply::finished, &eventLoop, &QEventLoop::quit);
    eventLoop.exec(QEventLoop::ExcludeUserInputEvents);
    {
        if (reply->error() == QNetworkReply::NoError) {
            // 请求成功
            QByteArray response = reply->readAll();
            qDebug() << "Response:" << QString(response);
            return  true;
        } else {
            // 请求失败
            qDebug() << "Error:" << reply->errorString();
             return  false;
        }
        reply->deleteLater();
    }

    return false;
}

bool MesDataManger::ProductInformation_check(QString FVoltageCalibration,QString FSoftwareVerificationCode,QString FSoftwareVersion,QString FProductCode,QString FResult)
{
    // 创建网络访问管理器
    QNetworkAccessManager manager;

    // 创建请求对象
    QNetworkRequest request(QUrl("http://139.9.77.203:9080/@server/api/openapi/common-operation/create"));
    request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json;charset=UTF-8");
    request.setRawHeader("Auth-Code", "U80bBNUYyuBTE86IJ312NVyur73hkrnB");

    // 创建JSON对象
    QJsonObject json;
    json["moduleCode"] = "jz_ProductInformation_check";
    QJsonObject data;
    data["FStationName"] = FStationName;
    data["FMachineCode"] = FMachineCode;
    data["FSN"] = FSN;
    data["FCheckDate"] = QDateTime::currentDateTime().toString("yyyy-MM-dd");
    data["FCheckUser"] = FCheckUser;
    data["FResult"] = FResult;
    QJsonArray FDetails;
    QJsonObject r1;
    r1["FVoltageCalibration"] = FVoltageCalibration;
    r1["FSoftwareVerificationCode"] = FSoftwareVerificationCode;
    r1["FSoftwareVersion"] = FSoftwareVersion;
    r1["FProductCode"] = FProductCode;
    FDetails.append(r1);
    data["FDetails"] = FDetails;
    json["data"] = data;

    QJsonDocument doc(json);
    QByteArray jsonData = doc.toJson();

    // 发送POST请求
    QNetworkReply *reply = manager.post(request, jsonData);

    QEventLoop eventLoop;
    QObject::connect(reply, &QNetworkReply::finished, &eventLoop, &QEventLoop::quit);
    eventLoop.exec(QEventLoop::ExcludeUserInputEvents);
    {
        if (reply->error() == QNetworkReply::NoError) {
            // 请求成功
            QByteArray response = reply->readAll();
            qDebug() << "Response:" << QString(response);
            return  true;
        } else {
            // 请求失败
            qDebug() << "Error:" << reply->errorString();
             return  false;
        }
        reply->deleteLater();
    }

    return false;
}



/*
 * FResult: OK/NG
 * DipAngleResultList:<角度> 单位是度
 * DipAngleTestList:<角度> 单位是度
 * DipAngleStandard 单位是度
 */
bool MesDataManger::DipAngle_check(QString FStationName,QString FMachineCode,QString FCheckDate,QString FCheckUser,QString FSN,QString FResult, QList<QString> DipAngleResultList , QList<QString> DipAngleTestList ,float DipAngleStandard)
{
    // 创建网络访问管理器
    QNetworkAccessManager manager;

    // 创建请求对象
    QNetworkRequest request(QUrl("http://139.9.77.203:9080/@server/api/openapi/common-operation/create"));
    request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json;charset=UTF-8");
    request.setRawHeader("Auth-Code", "U80bBNUYyuBTE86IJ312NVyur73hkrnB");

    // 创建JSON对象
    QJsonObject json;
    json["moduleCode"] = "jz_dipangle_check";
    QJsonObject data;
    data["FStationName"] = FStationName;
    data["FMachineCode"] = FMachineCode;
    data["FSN"] = FSN;
    data["FCheckDate"] = FCheckDate;
    data["FCheckUser"] = FCheckUser;
    data["FResult"] = FResult;
    data["DipAngleStandard"] = DipAngleStandard;

    QJsonArray FDetails;

    for(int i = 0; i < DipAngleTestList.size(); i++){
        QJsonObject r1;

        r1["FProjectName"] = QString("倾角 %1 度").arg(DipAngleTestList[i]);
        r1["FTestValue"] = DipAngleResultList[i];
        if(qAbs(DipAngleResultList[i].toFloat() - DipAngleTestList[i].toFloat())  > DipAngleStandard){
            r1["FResult"] = "NG";
        }
        else{
            r1["FResult"] = "OK";
        }
        FDetails.append(r1);
    }

    data["FDetails"] = FDetails;
    json["data"] = data;

    QJsonDocument doc(json);
    QByteArray jsonData = doc.toJson();

    // 发送POST请求
    QNetworkReply *reply = manager.post(request, jsonData);

    QEventLoop eventLoop;
    QObject::connect(reply, &QNetworkReply::finished, &eventLoop, &QEventLoop::quit);
    eventLoop.exec(QEventLoop::ExcludeUserInputEvents);
    {
        if (reply->error() == QNetworkReply::NoError) {
            // 请求成功
            QByteArray response = reply->readAll();
            qDebug() << "Response:" << QString(response);
            return  true;
        } else {
            // 请求失败
            qDebug() << "Error:" << reply->errorString();
             return  false;
        }
        reply->deleteLater();
    }

    return false;
}



/*
 * FResult: OK/NG
 * AzimuthResultList:<角度> 单位是度
 * AzimuthTestList:<角度> 单位是度
 * AzimuthStandard 单位是度
 */
bool MesDataManger::Azimuth_check(QString FStationName,QString FMachineCode,QString FCheckDate,QString FCheckUser,QString FSN,QString FResult, QList<QString> AzimuthResultList , QList<QString> AzimuthTestList , float AzimuthStandard)
{
    // 创建网络访问管理器
    QNetworkAccessManager manager;

    // 创建请求对象
    QNetworkRequest request(QUrl("http://139.9.77.203:9080/@server/api/openapi/common-operation/create"));
    request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json;charset=UTF-8");
    request.setRawHeader("Auth-Code", "U80bBNUYyuBTE86IJ312NVyur73hkrnB");

    // 创建JSON对象
    QJsonObject json;
    json["moduleCode"] = "jz_azimuth_check";
    QJsonObject data;
    data["FStationName"] = FStationName;
    data["FMachineCode"] = FMachineCode;
    data["FSN"] = FSN;
    data["FCheckDate"] = FCheckDate;
    data["FCheckUser"] = FCheckUser;
    data["FResult"] = FResult;
    data["AzimuthStandard"] = AzimuthStandard;

    QJsonArray FDetails;
    for(int i = 0; i < AzimuthTestList.size(); i++){
        QJsonObject r1;

        r1["FProjectName"] = QString("方位角 %1 度").arg(AzimuthTestList[i]);
        r1["FTestValue"] = AzimuthResultList[i];
        if(qAbs(AzimuthResultList[i].toFloat() - AzimuthTestList[i].toFloat())  > AzimuthStandard){
            r1["FResult"] = "NG";
        }
        else{
            r1["FResult"] = "OK";
        }
        FDetails.append(r1);
    }

    data["FDetails"] = FDetails;
    json["data"] = data;

    QJsonDocument doc(json);
    QByteArray jsonData = doc.toJson();

    // 发送POST请求
    QNetworkReply *reply = manager.post(request, jsonData);

    QEventLoop eventLoop;
    QObject::connect(reply, &QNetworkReply::finished, &eventLoop, &QEventLoop::quit);
    eventLoop.exec(QEventLoop::ExcludeUserInputEvents);
    {
        if (reply->error() == QNetworkReply::NoError) {
            // 请求成功
            QByteArray response = reply->readAll();
            qDebug() << "Response:" << QString(response);
            return  true;
        } else {
            // 请求失败
            qDebug() << "Error:" << reply->errorString();
             return  false;
        }
        reply->deleteLater();
    }

    return false;
}


/*
 * FResult: OK/NG
 * AngleCalibrationResultList:<结果> OK/NG
 * AzimuthTestList:<角度> 单位是度
 */
bool MesDataManger::AngleCalibration_check(QString FStationName,QString FMachineCode,QString FCheckDate,QString FCheckUser,QString FSN,QString FResult, QList<QString> AngleCalibrationResultList , QList<QString> AngleCalibrationTestList)
{
    // 创建网络访问管理器
    QNetworkAccessManager manager;

    // 创建请求对象
    QNetworkRequest request(QUrl("http://139.9.77.203:9080/@server/api/openapi/common-operation/create"));
    request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json;charset=UTF-8");
    request.setRawHeader("Auth-Code", "U80bBNUYyuBTE86IJ312NVyur73hkrnB");

    // 创建JSON对象
    QJsonObject json;
    json["moduleCode"] = "jz_anglecalibration_check";
    QJsonObject data;
    data["FStationName"] = FStationName;
    data["FMachineCode"] = FMachineCode;
    data["FSN"] = FSN;
    data["FCheckDate"] = FCheckDate;
    data["FCheckUser"] = FCheckUser;
    data["FResult"] = FResult;

    QJsonArray FDetails;
    for(int i = 0; i < AngleCalibrationTestList.size(); i++){
        QJsonObject r1;
        r1["FProjectName"] = QString("角度标定 %1 度").arg(AngleCalibrationTestList[i]);
        r1["FResult"] = AngleCalibrationResultList[i];
        FDetails.append(r1);
    }

    data["FDetails"] = FDetails;
    json["data"] = data;

    QJsonDocument doc(json);
    QByteArray jsonData = doc.toJson();

    // 发送POST请求
    QNetworkReply *reply = manager.post(request, jsonData);

    QEventLoop eventLoop;
    QObject::connect(reply, &QNetworkReply::finished, &eventLoop, &QEventLoop::quit);
    eventLoop.exec(QEventLoop::ExcludeUserInputEvents);
    {
        if (reply->error() == QNetworkReply::NoError) {
            // 请求成功
            QByteArray response = reply->readAll();
            qDebug() << "Response:" << QString(response);
            return  true;
        } else {
            // 请求失败
            qDebug() << "Error:" << reply->errorString();
             return  false;
        }
        reply->deleteLater();
    }
    return false;
}


/*
 * FResult: OK/NG
 * AzimuthResultList:<角度> 单位是度
 * AzimuthTestList:<角度> 单位是度
 * AzimuthStandard 单位是度
 */
bool MesDataManger::Angle_check(QString FStationName,QString FMachineCode,QString FCheckDate,QString FCheckUser,QString FSN,QString FResult,QString FNote,QString AngleCalibrationNote,QString AngleCalibrationResult, QList<QString> AngleCalibrationResultList , QList<QString> AngleCalibrationTestList,QString DipAngleNote,QString DipAngleResult,QList<QString> DipAngleResultList , QList<QString> DipAngleTestList ,float DipAngleStandard,QString AzimuthNote,QString AzimuthResult,QList<QString> AzimuthResultList , QList<QString> AzimuthTestList , float AzimuthStandard)
{
    // 创建网络访问管理器
    QNetworkAccessManager manager;

    // 创建请求对象
    QNetworkRequest request(QUrl("http://139.9.77.203:9080/@server/api/openapi/common-operation/create"));
    request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json;charset=UTF-8");
    request.setRawHeader("Auth-Code", "U80bBNUYyuBTE86IJ312NVyur73hkrnB");

    // 创建JSON对象
    QJsonObject json;
    json["moduleCode"] = "jz_angle_check";
    QJsonObject data;
    data["FStationName"] = FStationName;
    data["FMachineCode"] = FMachineCode;
    data["FSN"] = FSN;
    data["FCheckDate"] = FCheckDate;
    data["FCheckUser"] = FCheckUser;
    data["FResult"] = FResult;
    data["FNote"] = FNote;


    //标定数据写入
    QJsonObject AngleCalibrationData;
    AngleCalibrationData["FNote"] = AngleCalibrationNote;
    AngleCalibrationData["FResult"] = AngleCalibrationResult;
    QJsonArray AngleCalibrationDetails;
    if(AngleCalibrationResult != "NO"){
        for(int i = 0; i < AngleCalibrationTestList.size(); i++){
            QJsonObject r1;
            r1["FProjectName"] = QString("角度标定 %1 度").arg(AngleCalibrationTestList[i]);
            r1["FResult"] = AngleCalibrationResultList[i];
            AngleCalibrationDetails.append(r1);
        }
    }
    else{
        QJsonObject r1;
        r1["FProjectName"] = "";
        r1["FResult"] = "";
        AngleCalibrationDetails.append(r1);
    }
    AngleCalibrationData["FDetails"] = AngleCalibrationDetails;
    data["AngleCalibration_check"] = AngleCalibrationData;


    //倾角数据写入
    QJsonObject DipAngleData;
    DipAngleData["FNote"] = DipAngleNote;
    DipAngleData["FResult"] = DipAngleResult;
    DipAngleData["DipAngleStandard"] = DipAngleStandard;
    QJsonArray DipAngleDetails;
    if(DipAngleResult != "NO"){
        for(int i = 0; i < DipAngleTestList.size(); i++){
            QJsonObject r1;
            r1["FProjectName"] = QString("倾角 %1 度").arg(DipAngleTestList[i]);
            r1["FTestValue"] = DipAngleResultList[i];
            if(qAbs(DipAngleResultList[i].toFloat() - DipAngleTestList[i].toFloat())  > DipAngleStandard){
                r1["FResult"] = "NG";
            }
            else{
                r1["FResult"] = "OK";
            }
            DipAngleDetails.append(r1);
        }
    }
    else{
        QJsonObject r1;
        r1["FProjectName"] = "";
        r1["FTestValue"] = "";
        r1["FResult"] = "";
        DipAngleDetails.append(r1);
    }
    DipAngleData["FDetails"] = DipAngleDetails;
    data["DipAngle_check"] = DipAngleData;


    //方位角数据写入
    QJsonObject AzimuthData;
    AzimuthData["FNote"] = AzimuthNote;
    AzimuthData["FResult"] = AzimuthResult;
    AzimuthData["AzimuthStandard"] = AzimuthStandard;
    QJsonArray AzimuthDetails;
    if(AzimuthResult != "NO"){
        for(int i = 0; i < AzimuthTestList.size(); i++){
            QJsonObject r1;
            r1["FProjectName"] = QString("方位角 %1 度").arg(AzimuthTestList[i]);
            r1["FTestValue"] = AzimuthResultList[i];
            if(qAbs(AzimuthResultList[i].toFloat() - AzimuthTestList[i].toFloat())  > AzimuthStandard){
                r1["FResult"] = "NG";
            }
            else{
                r1["FResult"] = "OK";
            }
            AzimuthDetails.append(r1);
        }
    }
    else{
        QJsonObject r1;
        r1["FProjectName"] = "";
        r1["FTestValue"] = "";
        r1["FResult"] = "";
        AzimuthDetails.append(r1);
    }
    AzimuthData["FDetails"] = AzimuthDetails;
    data["Azimuth_check"] = AzimuthData;

    json["data"] = data;

    QJsonDocument doc(json);
    QByteArray jsonData = doc.toJson();

    // 发送POST请求
    QNetworkReply *reply = manager.post(request, jsonData);

    QEventLoop eventLoop;
    QObject::connect(reply, &QNetworkReply::finished, &eventLoop, &QEventLoop::quit);
    eventLoop.exec(QEventLoop::ExcludeUserInputEvents);
    {
        if (reply->error() == QNetworkReply::NoError) {
            // 请求成功
            QByteArray response = reply->readAll();
            qDebug() << "Response:" << QString(response);
            return  true;
        } else {
            // 请求失败
            qDebug() << "Error:" << reply->errorString();
             return  false;
        }
        reply->deleteLater();
    }

    return false;
}


bool MesDataManger::Phase_check(QString FStationName,QString FMachineCode,QString FCheckDate,QString FCheckUser,QString FSN,QString FResult,QString FNote,QString CalibrationNote,QString CalibrationResult, QList<QString> CalibrationResultList , QList<QString> CalibrationTestList,QString TestNote,QString TestResult,QList<QString> TestResultList , QList<QString> TestList ,QList<QString> TestErrorStandardList){
    // 创建网络访问管理器
    QNetworkAccessManager manager;

    // 创建请求对象
    QNetworkRequest request(QUrl("http://139.9.77.203:9080/@server/api/openapi/common-operation/create"));
    request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json;charset=UTF-8");
    request.setRawHeader("Auth-Code", "U80bBNUYyuBTE86IJ312NVyur73hkrnB");

    // 创建JSON对象
    QJsonObject json;
    json["moduleCode"] = "jz_angle_check";
    QJsonObject data;
    data["FStationName"] = FStationName;
    data["FMachineCode"] = FMachineCode;
    data["FSN"] = FSN;
    data["FCheckDate"] = FCheckDate;
    data["FCheckUser"] = FCheckUser;
    data["FResult"] = FResult;
    data["FNote"] = FNote;


    //标定数据写入
    QJsonObject CalibrationData;
    CalibrationData["FNote"] = CalibrationNote;
    CalibrationData["FResult"] = CalibrationResult;
    QJsonArray CalibrationDetails;
    if(CalibrationResult != "NO"){
        for(int i = 0; i < CalibrationTestList.size(); i++){
            QJsonObject r1;
            r1["FProjectName"] = QString("j标定 %1 M").arg(CalibrationTestList[i]);
            r1["FResult"] = CalibrationResultList[i];
            CalibrationDetails.append(r1);
        }
    }
    else{
        QJsonObject r1;
        r1["FProjectName"] = "";
        r1["FResult"] = "";
        CalibrationDetails.append(r1);
    }
    CalibrationData["FDetails"] = CalibrationDetails;
    data["Calibration_check"] = CalibrationData;


    //精度数据写入
    QJsonObject TestData;
    TestData["FNote"] = TestNote;
    TestData["FResult"] = TestResult;
    QJsonArray TestDetails;
    if(TestResult != "NO"){
        for(int i = 0; i < TestList.size(); i++){
            QJsonObject r1;
            r1["FProjectName"] = QString("距离 %1 M").arg(TestList[i]);
            r1["FTestValue"] = TestResultList[i];
            r1["FErrorStandard"] = TestErrorStandardList[i];
            if(qAbs(TestResultList[i].toFloat() - TestList[i].toFloat())  > TestErrorStandardList[i].toFloat()){
                r1["FResult"] = "NG";
            }
            else{
                r1["FResult"] = "OK";
            }
            TestDetails.append(r1);
        }
    }
    else{
        QJsonObject r1;
        r1["FProjectName"] = "";
        r1["FTestValue"] = "";
        r1["FResult"] = "";
        TestDetails.append(r1);
    }
    TestData["FDetails"] = TestDetails;
    data["Test_check"] = TestData;

    json["data"] = data;

    QJsonDocument doc(json);
    QByteArray jsonData = doc.toJson();

    // 发送POST请求
    QNetworkReply *reply = manager.post(request, jsonData);

    QEventLoop eventLoop;
    QObject::connect(reply, &QNetworkReply::finished, &eventLoop, &QEventLoop::quit);
    eventLoop.exec(QEventLoop::ExcludeUserInputEvents);
    {
        if (reply->error() == QNetworkReply::NoError) {
            // 请求成功
            QByteArray response = reply->readAll();
            qDebug() << "Response:" << QString(response);
            return  true;
        } else {
            // 请求失败
            qDebug() << "Error:" << reply->errorString();
             return  false;
        }
        reply->deleteLater();
    }
   return false;
}
