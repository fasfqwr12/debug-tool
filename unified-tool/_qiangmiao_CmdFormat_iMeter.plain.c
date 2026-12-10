#ifdef CmdPk_iMeter
#include "CmdFormat_iMeter.h"

stCmdPack_PARM CmdPack_PARM, *pCmdPack_PARM = (stCmdPack_PARM *)&CmdPack_PARM; //Command parameter

stCmdPackage CmdPackage, *pCmdPackage        = (stCmdPackage *)&CmdPackage;
stCmdPackage CmdPackage_Resp, *pCmdPack_Resp = (stCmdPackage *)&CmdPackage_Resp;

const uint8_t CmdPackList[CmdPackList_NUM] = {
    iMeter_Baud_9600_CMD,
    iMeter_Baud_14400_CMD,
    iMeter_Baud_19200_CMD,
    iMeter_Baud_38400_CMD,
    iMeter_Baud_57600_CMD,
    iMeter_Baud_115200_CMD,
    iMeter_Baud_128000_CMD,
    iMeter_Baud_230400_CMD,

    iMeter_Single_CMD,     //Single measurement
    iMeter_Continuous_CMD, //Continuous measurement
    iMeter_Standby_CMD     //standby(stop continuous measurement)
};

#define PackRxbuffer_SIZE iMeterCmdPack_SIZE * 2
uint8_t CmdPackRxBuffer[PackRxbuffer_SIZE] = {0};
//-------------------------------------------------------------------------------------------------
void CmdPack_PARM_Init(stCmdPack_PARM *pcp_parm)
{
    pcp_parm->Rx         = 0;
    pcp_parm->Rx_prev    = 0;
    pcp_parm->CmdLine_En = 1;
    pcp_parm->CmdPack_En = 0;
    pcp_parm->CmdClass   = CC_CmdLine;

    pcp_parm->CmdReg      = 0;
    pcp_parm->CmdPackType = CP_VOID;
    pcp_parm->SendPack    = 0;
    pcp_parm->NewCmd      = 0;

    pcp_parm->RespPack.Dist    = 0;
    pcp_parm->RespPack.Status  = 0;
    pcp_parm->RespPack.bufsize = 0;
    pcp_parm->RespPack.pbuffer = NULL;
}
//-------------------------------------------------------------------------------------------------
void CmdPack_Init(stCmdPackage *pCmdPack)
{
    uint8_t chksum = 0;

    pCmdPack->Header = iMeterCmdPack_Header;

    pCmdPack->Command = iMeter_Standby_CMD;
    //pCmdPack->Command=iMeter_Baud_230400_CMD;

    pCmdPack->Statuts   = 0;
    pCmdPack->preserved = 0XFF;
    pCmdPack->DATA_H    = 0;
    pCmdPack->DATA_L    = 0;

    chksum             = CmdPack_CheckSum_Calc(pCmdPack);
    pCmdPack->CheckSum = chksum;
}
//-------------------------------------------------------------------------------------------------
void CmdPack_Decode(stCmdPack_PARM *pcp_parm)
{
    static uint8_t CmdPack_Counter = 0, CmdPack_Index = 0;
    static uint8_t header_search_En = 1, index_offset = 0;
    uint8_t        index = 0, header_inbuffer = 0;
    uint8_t        calc_checksum = 0;

    if (pcp_parm->CmdPack_En)
    {
        if (CmdPack_Index < PackRxbuffer_SIZE - 1)
        {
            CmdPackRxBuffer[CmdPack_Index++] = pcp_parm->Rx;
            CmdPack_Counter++;
        }
        else
        {
            header_search_En = 1;
            CmdPack_Index    = 0;
            CmdPack_Counter  = 0;
        }
        //printf("load CmdPack, index_ofset:%d\n",index_offset);
        if (CmdPack_Counter >= iMeterCmdPack_SIZE)
        {
            memcpy((uint8_t *)pCmdPackage, CmdPackRxBuffer + index_offset, iMeterCmdPack_SIZE);

            calc_checksum = CmdPack_CheckSum_Calc(pCmdPackage);
            // printf("------------\n");
            //printf("pack Checksum:0x%X\n",pCmdPackage->CheckSum);
            //printf("calc Checksum:0x%X\n",calc_checksum);
            // printf("Rx_prev:0x%X\t\tRx:0x%X\n", pCPS->Rx_prev,pCPS->Rx);
            // buffer_Dump(CmdPackRxBuffer,PackRxbuffer_SIZE);
            // printf("------------\n");

            if (calc_checksum == pCmdPackage->CheckSum)
            {
                //printf("[[[[received valild CmdPack]]]]\n");
                header_search_En     = 1;
                CmdPack_Counter      = 0;
                CmdPack_Index        = 0;
                pcp_parm->CmdLine_En = 1;
                pcp_parm->CmdPack_En = 0;

                //printf("Enter CmdReg:%d\n",pMComPack->Command);
                pCmdPack_PARM->CmdReg = pCmdPackage->Command;
                CmdPack_Determine(pCmdPack_PARM);
                //printf("NewCmd:%d\n",pCmdPack_PARM->NewCmd);

                memset(CmdPackRxBuffer, 0, PackRxbuffer_SIZE);
            }
            else
            {
                //search header in buffer
               // printf("checksum/Tail error\n");
                //buffer_Dump(CmdPackRxBuffer,16);
                header_inbuffer = 0;
                for (index = 2; index < iMeterCmdPack_SIZE + 2; index++)
                { //depend on byte number of header
                    if ((CmdPackRxBuffer[index] == iMeterCmdPack_Header_1) && (CmdPackRxBuffer[index + 1] == iMeterCmdPack_Header_2))
                    {
                        //printf("header in buffer, index=%d\n",index);
                        CmdPack_Counter -= index;
                        //CmdPack_Index=CmdPack_Counter+index;
                        index_offset     = index;
                        header_inbuffer  = 1;
                        break;
                    }
                }
                // printf("header_inbuffer:%d\n",header_inbuffer);
                // printf("\t\tCmdPack_Counter:%d\n",CmdPack_Counter);
                // printf("\t\tCmdPack_Index:%d\n",CmdPack_Index);
                // printf("\t\tindex:%d\n",index);
                // printf("\t\tindex_offset:%d\n",index_offset);
                // printf("\t\tRx:%d\n",pCPS->Rx);
                // buffer_Dump(CmdPackRxBuffer,16);

                if (!header_inbuffer)
                {
                    //printf("unable to receive full cmdpack\n");
                    header_search_En     = 1;
                    CmdPack_Counter      = 0;
                    pcp_parm->CmdLine_En = 1;
                    pcp_parm->CmdPack_En = 0;
                    memset(CmdPackRxBuffer, 0, PackRxbuffer_SIZE);
                }
            }
        }
    }

    if ((pcp_parm->Rx_prev == iMeterCmdPack_Header_1) && (pcp_parm->Rx == iMeterCmdPack_Header_2) && header_search_En)
    {
        //printf("header found, reset index\n");
        header_search_En     = 0;
        pcp_parm->CmdLine_En = 0;
        pcp_parm->CmdPack_En = 1;
        CmdPackRxBuffer[0]   = pcp_parm->Rx_prev;
        CmdPackRxBuffer[1]   = pcp_parm->Rx;
        CmdPack_Counter      = 2;
        CmdPack_Index        = 2;
        index_offset         = 0;
    }
}
//-------------------------------------------------------------------------------------------------
void CmdPack_Determine(stCmdPack_PARM *pcp_parm)
{
    uint8_t cnt           = 0;
    pcp_parm->CmdPackType = CP_VOID;
    pcp_parm->NewCmd      = 0;

    for (cnt = 0; cnt < CmdPackList_NUM; cnt++)
    {
        if (pcp_parm->CmdReg == CmdPackList[cnt])
        {
            pcp_parm->CmdPackType = cnt;
            //printf("Command is found\n");

            pcp_parm->CmdClass = CC_CmdPack;
            break;
        }
    }

    if (pcp_parm->CmdReg == iMeter_Single_CMD || pcp_parm->CmdReg == iMeter_Continuous_CMD || pcp_parm->CmdReg == iMeter_Standby_CMD)
    {
        pcp_parm->SendPack = 1;
    }

    if (pcp_parm->CmdPackType != CP_VOID)
    {
        pcp_parm->NewCmd = 1;
    }
}
//-------------------------------------------------------------------------------------------------
void CmdPack_Resp_Proc(stCmdPack_PARM *pcp_parm)
{
    uint8_t  checksum = 0;
    uint16_t temp     = 0;

    if (pcp_parm->CmdPackType == CP_SingleMd || pcp_parm->CmdPackType == CP_ContiMd)
    {
        temp                    = pcp_parm->RespPack.Dist;
        CmdPackage_Resp.Command = 0x88;
    }
    else if (pcp_parm->CmdPackType == CP_StandbyMd)
    {
        temp                    = 0xFFFF;
        CmdPackage_Resp.Command = 0x8E;
    }

    pcp_parm->RespPack.bufsize = iMeterCmdPack_SIZE;

    CmdPackage_Resp.Header    = iMeterCmdPack_Header;
    CmdPackage_Resp.Statuts   = 0x01;
    CmdPackage_Resp.preserved = 0xFF;
    CmdPackage_Resp.DATA_H    = (temp >> 8) & 0xFF;
    CmdPackage_Resp.DATA_L    = (temp) & 0xFF;

    CmdPackage_Resp.CheckSum = CmdPack_CheckSum_Calc(pCmdPack_Resp);

    pcp_parm->RespPack.pbuffer = (uint8_t *)&CmdPackage_Resp;
}
//-------------------------------------------------------------------------------------------------
uint8_t CmdPack_CheckSum_Calc(stCmdPackage *pcp)
{
    uint8_t  idx = 0;
    uint8_t *ptr = (uint8_t *)pcp;

    uint16_t sum = 0;

    for (idx = 2; idx <= 6; idx++)
    {
        sum += *(ptr + idx);
    }
    return (sum & 0xff);
}
//-------------------------------------------------------------------------------------------------
uint32_t BaudRateQuery(uint8_t Cmd)
{
#define BaudRate_NUM 8
    uint32_t rtv = 0;

    const uint32_t BaudRate_List[BaudRate_NUM] = {
        9600, 14400, 19200, 38400,
        57600, 115200, 128000, 230400};

    if (Cmd < BaudRate_NUM)
        rtv = BaudRate_List[Cmd];
    else
        rtv = 0;

    return rtv;
}
//-------------------------------------------------------------------------------------------------
uint8_t CmdPack_Resp_CmdQuery(uint8_t Cmd)
{
    uint8_t cmd_rtv = 0;
    if (Cmd == iMeter_Single_CMD || Cmd == iMeter_Continuous_CMD)
    {
        cmd_rtv = 0x88;
    }
    else if (Cmd == iMeter_Standby_CMD)
    {
        cmd_rtv = 0x8E;
    }

    return cmd_rtv;
}

#endif
